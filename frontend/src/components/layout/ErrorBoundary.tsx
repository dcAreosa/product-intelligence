import { Component, type ReactNode } from "react";
import { AnalyticalState } from "../analytical/AnalyticalState";

export interface ErrorBoundaryProps {
  children: ReactNode;
  /** Changing this key (e.g. route pathname + search) resets a caught rendering error (F04). */
  resetKey?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = {
    hasError: false,
    message: "",
  };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      message: error.message || "Unexpected rendering failure.",
    };
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, message: "" });
    }
  }

  private handleReset = () => {
    this.setState({ hasError: false, message: "" });
  };

  render(): ReactNode {
    if (this.state.hasError) {
      return (
        <AnalyticalState
          kind="error"
          title="Workspace rendering error"
          description={this.state.message}
          actionLabel="Reload workspace view"
          onAction={this.handleReset}
        />
      );
    }
    return this.props.children;
  }
}
