import { afterEach, beforeEach, vi } from "vitest";
import { cleanup, configure } from "@testing-library/react";

// findBy* and waitFor give up after 1 second by default, which a loaded machine
// can miss while a page's data is still resolving. An element that never
// appears still fails the test.
configure({ asyncUtilTimeout: 4000 });

beforeEach(() => {
  HTMLElement.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
