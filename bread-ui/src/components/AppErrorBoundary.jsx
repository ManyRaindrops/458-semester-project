import { Component } from "react";
import { Alert, Button, Stack, Typography } from "@mui/material";

/** Keep an unexpected render error from leaving the whole application blank. */
export default class AppErrorBoundary extends Component {
  state = { hasError: false };

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error, info) {
    console.error("BREAD encountered a rendering error", error, info.componentStack);
  }

  render() {
    if (this.state.hasError) {
      return (
        <Stack role="alert" spacing={2} sx={{ maxWidth: 640, mx: "auto", p: 3 }}>
          <Alert severity="error">
            <Typography component="div" fontWeight={600}>This screen could not be displayed.</Typography>
            <Typography component="div" variant="body2">
              Your saved plans are unchanged. Reload the app to try again.
            </Typography>
          </Alert>
          <Button variant="contained" onClick={() => window.location.reload()}>
            Reload app
          </Button>
        </Stack>
      );
    }
    return this.props.children;
  }
}
