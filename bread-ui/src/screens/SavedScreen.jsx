import {
  Avatar,
  Card,
  IconButton,
  List,
  ListItem,
  ListItemAvatar,
  ListItemButton,
  ListItemText,
} from "@mui/material";
import BookmarkBorderIcon from "@mui/icons-material/BookmarkBorder";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import RamenDiningOutlinedIcon from "@mui/icons-material/RamenDiningOutlined";
import EmptyState from "../components/EmptyState.jsx";
import { formatTime } from "../utils.js";

/** Screen 4: plans saved to this device (localStorage). */
export default function SavedScreen({ plans, onOpen, onDelete, onGoPantry }) {
  const safePlans = Array.isArray(plans) ? plans.filter((plan) => plan && typeof plan === "object") : [];
  if (safePlans.length === 0) {
    return (
      <EmptyState
        Icon={BookmarkBorderIcon}
        title="Your saved plans live here"
        body="Build a prep plan and tap Save plan to keep it on this device."
        actionLabel="Start a plan"
        onAction={onGoPantry}
      />
    );
  }

  return (
    <Card>
      <List disablePadding>
        {safePlans.map((plan, i) => {
          const first = Array.isArray(plan.scheduleBlocks) ? plan.scheduleBlocks.find((block) => block && typeof block === "object") : null;
          const day = typeof first?.day === "string" && first.day.trim() ? first.day : "Day not specified";
          const time = first ? formatTime(first.start_time) : "";
          const when = first ? `${day}${time ? ` ${time}` : ""} · ` : "";
          const title = typeof plan.selectedRecipe?.title === "string" && plan.selectedRecipe.title.trim()
            ? plan.selectedRecipe.title
            : "Recipe name not specified";
          const servings = Number.isFinite(plan.servings) && plan.servings > 0
            ? `${plan.servings} ${plan.servings === 1 ? "serving" : "servings"}`
            : "Servings not specified";
          return (
            <ListItem
              key={plan.id}
              disablePadding
              divider={i < safePlans.length - 1}
              secondaryAction={
                <IconButton edge="end" aria-label={`Delete ${title}`} onClick={() => onDelete(plan.id)}>
                  <DeleteOutlineIcon />
                </IconButton>
              }
            >
              <ListItemButton onClick={() => onOpen(plan)}>
                <ListItemAvatar>
                  <Avatar
                    variant="rounded"
                    sx={{ bgcolor: "primaryContainer.main", color: "primaryContainer.contrastText", borderRadius: "12px" }}
                  >
                    <RamenDiningOutlinedIcon />
                  </Avatar>
                </ListItemAvatar>
                <ListItemText
                  primary={title}
                  secondary={`${when}${servings}`}
                />
              </ListItemButton>
            </ListItem>
          );
        })}
      </List>
    </Card>
  );
}
