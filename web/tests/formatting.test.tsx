import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { FormattedTextEditor } from "../src/components/FormattedTextEditor";
import { FormattedText } from "../src/formatting";

describe("posting formatting", () => {
  it("shows three heading sizes, emphasis, both kinds of list and links", () => {
    const { container } = render(<FormattedText text={[
      "# About us", "We are **small** and *calm*.", "",
      "## What you'll do", "- Build things", "- Ship them", "",
      "### Steps", "1. Apply", "2) Talk to us", "",
      "Read [our blog](https://example.test/blog) or write to first_last@example.test",
    ].join("\n")} />);
    expect(container.querySelector("h2")?.textContent).toBe("About us");
    expect(container.querySelector("h3")?.textContent).toBe("What you'll do");
    expect(container.querySelector("h4")?.textContent).toBe("Steps");
    expect(container.querySelector("strong")?.textContent).toBe("small");
    expect(container.querySelector("em")?.textContent).toBe("calm");
    expect([...container.querySelectorAll("ul li")].map((li) => li.textContent)).toEqual(["Build things", "Ship them"]);
    expect([...container.querySelectorAll("ol li")].map((li) => li.textContent)).toEqual(["Apply", "Talk to us"]);
    expect(screen.getByRole("link", { name: "our blog" }).getAttribute("href")).toBe("https://example.test/blog");
    // Underscores are ordinary text, so addresses survive.
    expect(container.textContent).toContain("first_last@example.test");
  });

  it("never turns a posting into markup or a script link", () => {
    const { container } = render(<FormattedText text={"**<img src=x onerror=alert(1)>**\n\n[click](javascript:alert(1))"} />);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
    expect(container.textContent).toContain("[click](javascript:alert(1))");
  });
});

function Editor({ initial = "" }: { initial?: string }) {
  const [value, setValue] = useState(initial);
  return <><label htmlFor="posting">Posting</label><FormattedTextEditor id="posting" label="Posting" value={value} onChange={setValue} /></>;
}
const box = () => screen.getByLabelText("Posting") as HTMLTextAreaElement;

describe("the formatting toolbar", () => {
  it("makes the selected words bold, and bold again makes them plain", () => {
    render(<Editor initial="We hire people" />);
    box().setSelectionRange(8, 14);
    fireEvent.click(screen.getByRole("button", { name: "Bold" }));
    expect(box().value).toBe("We hire **people**");
    box().setSelectionRange(8, 18);
    fireEvent.click(screen.getByRole("button", { name: "Bold" }));
    expect(box().value).toBe("We hire people");
  });

  it("turns lines into bullets or numbers, and sets heading sizes", () => {
    render(<Editor initial={"Build things\nShip them"} />);
    box().setSelectionRange(0, box().value.length);
    fireEvent.click(screen.getByRole("button", { name: "Numbered list" }));
    expect(box().value).toBe("1. Build things\n2. Ship them");
    box().setSelectionRange(0, box().value.length);
    fireEvent.click(screen.getByRole("button", { name: "Bullet points" }));
    expect(box().value).toBe("- Build things\n- Ship them");
    box().setSelectionRange(0, 3);
    fireEvent.change(screen.getByLabelText("Text size"), { target: { value: "2" } });
    expect(box().value).toBe("## Build things\n- Ship them");
  });

  it("carries a list on when Enter is pressed, and ends it on an empty point", () => {
    render(<Editor initial="- First" />);
    box().setSelectionRange(7, 7);
    fireEvent.keyDown(box(), { key: "Enter" });
    expect(box().value).toBe("- First\n- ");
    box().setSelectionRange(10, 10);
    fireEvent.keyDown(box(), { key: "Enter" });
    expect(box().value).toBe("- First\n");
  });

  it("previews the text as candidates will see it", () => {
    render(<Editor initial={"## Role\n- One"} />);
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    const preview = screen.getByRole("region", { name: "Preview of Posting" });
    expect(preview.querySelector("h3")?.textContent).toBe("Role");
    expect(preview.querySelector("li")?.textContent).toBe("One");
    fireEvent.click(screen.getByRole("button", { name: "Write" }));
    expect(screen.queryByRole("region", { name: "Preview of Posting" })).toBeNull();
  });
});
