"""FastAPI entry point for the local SQLite-backed BREAD prototype."""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, model_validator
from ranker import get_recipe, initialize_recommender, rank_recipes as rank_catalog_recipes
from scheduler import create_schedule

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
def initialize_local_services():
    """Initialize SQLite and cache sparse ingredient vectors once per process."""
    initialize_recommender()

class TimeWindow(BaseModel):
    """A user's available time interval, using 24-hour ``HH:MM`` strings."""

    id: int
    day: str
    start: str
    end: str

    @model_validator(mode="after")
    def validate_interval(self):
        def minutes(value: str) -> int:
            if len(value) != 5 or value[2] != ":" or not value.replace(":", "").isdigit():
                raise ValueError("time must use HH:MM")
            hour, minute = map(int, value.split(":"))
            if hour > 23 or minute > 59:
                raise ValueError("time must be a valid 24-hour HH:MM value")
            return hour * 60 + minute
        if minutes(self.end) <= minutes(self.start):
            raise ValueError("window end must be later than its start on the same day")
        return self

class RankRequest(BaseModel):
    """Inputs accepted by ``POST /api/rank``."""

    pantry_text: str
    exclusions: list[str]
    equipment: list[str]
    free_windows: list[TimeWindow] = Field(min_length=1)

class ScheduleRequest(BaseModel):
    """Inputs accepted by ``POST /api/schedule``."""

    recipe_id: str
    servings: int = Field(ge=1, le=24)
    free_windows: list[TimeWindow] = Field(min_length=1)

@app.get("/health")
def health():
    """Report API and local catalog availability."""
    return {"status": "ok", "recipe_count": initialize_recommender()}

@app.post("/api/rank")
def rank_recipes(req: RankRequest):
    """Rank compatible entries from the local curated recipe catalog."""
    return rank_catalog_recipes(
        req.pantry_text,
        req.exclusions,
        req.equipment,
        [window.model_dump() for window in req.free_windows],
    )

@app.post("/api/schedule")
def generate_schedule(req: ScheduleRequest):
    """Build a schedule for a selected recipe from the local catalog."""
    recipe = get_recipe(req.recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found in catalog")
    windows_dicts = [w.model_dump() for w in req.free_windows]
    return create_schedule(recipe, req.servings, windows_dicts)
