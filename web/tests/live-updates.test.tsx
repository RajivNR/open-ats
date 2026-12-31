import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { emitLiveEvent, useLiveUpdates } from "../src/live";

function Watcher({ job, onChange }: { job: string; onChange: () => void }) {
  useLiveUpdates((event) => event.job === job, onChange, 50);
  return null;
}

describe("live updates", () => {
  it("reloads once for a burst of matching changes, and ignores others", async () => {
    vi.useFakeTimers();
    const reload = vi.fn();
    render(<Watcher job="j1" onChange={reload} />);
    emitLiveEvent({ kind: "application", job: "j2", candidate: "c", application: "a" });
    emitLiveEvent({ kind: "application", job: "j1", candidate: "c", application: "a" });
    emitLiveEvent({ kind: "interview", job: "j1", candidate: "c", application: "a" });
    vi.advanceTimersByTime(60);
    expect(reload).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
});
