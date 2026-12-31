import { Component, type ReactNode } from "react";

/** Includes failed lazy page imports. A reload also clears their rejected promise. */
export class AppErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return <main className="page narrow">
        <h1>This page could not open</h1>
        <p role="alert">Reload the page to try again. Changes you have not saved may need to be entered again.</p>
        <button type="button" onClick={() => window.location.reload()}>Reload page</button>
      </main>;
    }
    return this.props.children;
  }
}
