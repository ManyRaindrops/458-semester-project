import { useState } from "react";
import {
  Box,
  Button,
  Card,
  Checkbox,
  Chip,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import AutoAwesomeIcon from "@mui/icons-material/AutoAwesome";
import BookmarkAddOutlinedIcon from "@mui/icons-material/BookmarkAddOutlined";
import BookmarkAddedIcon from "@mui/icons-material/BookmarkAdded";
import CheckIcon from "@mui/icons-material/Check";
import EditOutlinedIcon from "@mui/icons-material/EditOutlined";
import EventNoteOutlinedIcon from "@mui/icons-material/EventNoteOutlined";
import OfflineBoltOutlinedIcon from "@mui/icons-material/OfflineBoltOutlined";
import WarningAmberIcon from "@mui/icons-material/WarningAmber";
import EmptyState from "../components/EmptyState.jsx";
import { DAYS, formatIngredientQuantity, formatTime, isFoodSafetyStep } from "../utils.js";

function SourceChip({ source }) {
  const isAi = source === "gemini";
  return (
    <Chip
      size="small"
      icon={isAi ? <AutoAwesomeIcon /> : <OfflineBoltOutlinedIcon />}
      label={isAi ? "Scheduled by Gemini" : "Offline fallback schedule"}
      sx={{
        bgcolor: isAi ? "secondaryContainer.main" : "action.selected",
        color: isAi ? "secondaryContainer.contrastText" : "text.primary",
        "& .MuiChip-icon": { color: "inherit" },
      }}
    />
  );
}

function groupByDay(blocks) {
  const groups = {};
  const safeBlocks = Array.isArray(blocks) ? blocks.filter((block) => block && typeof block === "object") : [];
  for (const block of safeBlocks) {
    const day = typeof block.day === "string" && block.day.trim() ? block.day : "Day not specified";
    (groups[day] ||= []).push(block);
  }
  return Object.entries(groups).sort(([a], [b]) => DAYS.indexOf(a) - DAYS.indexOf(b));
}

function TimelineStep({ block, editing, onToggle, onChange }) {
  const stepText = typeof block.step_text === "string" && block.step_text.trim()
    ? block.step_text
    : "Step not specified";
  const startTime = formatTime(block.start_time);
  const endTime = formatTime(block.end_time);
  const hasDuration = typeof block.duration_min === "number" && Number.isFinite(block.duration_min);
  const safety = isFoodSafetyStep(block.step_text);
  return (
    <Box sx={{ display: "flex", gap: 1.5, pb: 2, position: "relative" }}>
      <Checkbox
        checked={!!block.checked}
        onChange={onToggle}
        sx={{ p: 0.5, alignSelf: "flex-start", bgcolor: "background.default", zIndex: 1 }}
        slotProps={{ input: { "aria-label": `Done: ${stepText}` } }}
      />
      <Box sx={{ flex: 1, minWidth: 0 }}>
        {editing ? (
          <Stack spacing={1}>
            <Stack direction="row" spacing={1}>
              <TextField
                size="small"
                type="time"
                label="Start"
                value={typeof block.start_time === "string" ? block.start_time : ""}
                onChange={(e) => onChange("start_time", e.target.value)}
                slotProps={{ inputLabel: { shrink: true } }}
              />
              <TextField
                size="small"
                type="time"
                label="End"
                value={typeof block.end_time === "string" ? block.end_time : ""}
                onChange={(e) => onChange("end_time", e.target.value)}
                slotProps={{ inputLabel: { shrink: true } }}
              />
            </Stack>
            <TextField
              size="small"
              multiline
              label="Step"
              value={typeof block.step_text === "string" ? block.step_text : ""}
              onChange={(e) => onChange("step_text", e.target.value)}
            />
          </Stack>
        ) : (
          <>
            <Typography variant="caption" color="text.secondary">
              {startTime && endTime
                ? `${startTime} – ${endTime}`
                : "Time not specified"}
              {hasDuration ? ` · ${block.duration_min} min` : ""}
            </Typography>
            <Typography
              variant="body2"
              sx={{
                textDecoration: block.checked ? "line-through" : "none",
                color: block.checked ? "text.secondary" : "text.primary",
              }}
            >
              {stepText}
            </Typography>
            {safety && (
              <Stack direction="row" spacing={0.5} sx={{ alignItems: "center", color: "warning.main", mt: 0.5 }}>
                <WarningAmberIcon sx={{ fontSize: 16 }} />
                <Typography variant="caption">Food safety: check the internal temperature</Typography>
              </Stack>
            )}
          </>
        )}
      </Box>
    </Box>
  );
}

/** Screen 3: scaled shopping list + AI prep schedule laid out on a timeline. */
export default function PlanScreen({
  recipe,
  servings,
  source,
  shoppingList,
  setShoppingList,
  blocks,
  setBlocks,
  onSave,
  isSaved,
  onGoRecipes,
}) {
  const [editing, setEditing] = useState(false);
  const safeShoppingList = Array.isArray(shoppingList)
    ? shoppingList.filter((item) => item && typeof item === "object")
    : [];
  const safeBlocks = Array.isArray(blocks)
    ? blocks.filter((block) => block && typeof block === "object")
    : [];
  const hasServings = typeof servings === "number" && Number.isFinite(servings) && servings > 0;

  if (!recipe) {
    return (
      <EmptyState
        Icon={EventNoteOutlinedIcon}
        title="No plan yet"
        body="Pick a recipe and Bread will fit the prep steps into your free time."
        actionLabel="Browse recipes"
        onAction={onGoRecipes}
      />
    );
  }

  const toggleShop = (id) =>
    setShoppingList(safeShoppingList.map((item) => (item.id === id ? { ...item, checked: !item.checked } : item)));
  const toggleBlock = (id) =>
    setBlocks(safeBlocks.map((block) => (block.id === id ? { ...block, checked: !block.checked } : block)));
  const updateBlock = (id, field, value) =>
    setBlocks(safeBlocks.map((block) => (block.id === id ? { ...block, [field]: value } : block)));

  const doneCount = safeBlocks.filter((block) => block.checked).length;

  return (
    <>
      <Box sx={{ mb: 2 }}>
        <Typography variant="h5" component="h2" sx={{ mb: 1 }}>
          {typeof recipe.title === "string" && recipe.title.trim() ? recipe.title : "Recipe name not specified"}
        </Typography>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
          <SourceChip source={source} />
          <Typography variant="body2" color="text.secondary">
            {hasServings ? `${servings} ${servings === 1 ? "serving" : "servings"}` : "Servings not specified"}
            {typeof recipe.total_minutes === "number" && Number.isFinite(recipe.total_minutes)
              ? ` · ${recipe.total_minutes} min`
              : " · Time not specified"}
          </Typography>
        </Stack>
        {recipe.base_servings == null && (
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.75 }}>
            The source serving count is unknown. Shopping quantities are shown as provided and are not scaled.
          </Typography>
        )}
      </Box>

      <Typography variant="subtitle2" color="text.secondary" sx={{ mb: 1 }}>
        Shopping list
      </Typography>
      <Card sx={{ mb: 3 }}>
        {safeShoppingList.length > 0 ? (
          <List disablePadding>
            {safeShoppingList.map((item, i) => (
              <ListItem key={item.id ?? `shopping-${i}`} disablePadding divider={i < safeShoppingList.length - 1}>
                <ListItemButton onClick={() => toggleShop(item.id)} dense>
                  <ListItemIcon sx={{ minWidth: 40 }}>
                    <Checkbox edge="start" checked={item.checked} tabIndex={-1} disableRipple />
                  </ListItemIcon>
                  <ListItemText
                    primary={formatIngredientQuantity(item, servings, recipe.base_servings)}
                    sx={{
                      textDecoration: item.checked ? "line-through" : "none",
                      color: item.checked ? "text.secondary" : "text.primary",
                    }}
                  />
                </ListItemButton>
              </ListItem>
            ))}
          </List>
        ) : (
          <Typography sx={{ p: 2 }} color="text.secondary">
            You already have everything.
          </Typography>
        )}
      </Card>

      <Stack direction="row" sx={{ alignItems: "center", mb: 1 }}>
        <Typography variant="subtitle2" color="text.secondary" sx={{ flex: 1 }}>
          Prep schedule · {doneCount}/{safeBlocks.length} done
        </Typography>
        <Button
          size="small"
          startIcon={editing ? <CheckIcon /> : <EditOutlinedIcon />}
          onClick={() => setEditing(!editing)}
        >
          {editing ? "Done" : "Edit"}
        </Button>
      </Stack>

      {groupByDay(safeBlocks).map(([day, dayBlocks]) => (
        <Box key={day} sx={{ mb: 2 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 500, mb: 1 }}>
            {day}
          </Typography>
          {/* vertical timeline line behind the checkboxes */}
          <Box sx={{ position: "relative", "&::before": { content: '""', position: "absolute", left: 16, top: 8, bottom: 16, borderLeft: 2, borderColor: "primary.main", opacity: 0.4 } }}>
            {dayBlocks.map((block, index) => (
              <TimelineStep
                key={block.id ?? `${day}-step-${index}`}
                block={block}
                editing={editing}
                onToggle={() => toggleBlock(block.id)}
                onChange={(field, value) => updateBlock(block.id, field, value)}
              />
            ))}
          </Box>
        </Box>
      ))}

      <Box sx={{ display: "flex", justifyContent: "flex-end", mt: 2 }}>
        <Button
          variant="contained"
          size="large"
          startIcon={isSaved ? <BookmarkAddedIcon /> : <BookmarkAddOutlinedIcon />}
          onClick={onSave}
        >
          {isSaved ? "Saved" : "Save plan"}
        </Button>
      </Box>
    </>
  );
}
