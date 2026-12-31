/**
 * The pipeline board.
 *
 * The research names click cost as the loudest complaint about the incumbents,
 * so this screen is built keyboard-first and the mouse is the fallback. Moving
 * someone forward is one key. Rejecting is two, and the second one is the
 * reason, because the database will not accept a rejection without it.
 *
 * Dispositions are applied optimistically and rolled back if the server refuses.
 * A recruiter working a queue of two hundred should never wait on a round trip
 * to see the card move.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { SavedWorkspaceViews } from "../components/WorkspaceViews";
import { api, ApiError, errorMessage, type Board as BoardData, type BoardCard, type StageColumn } from "../api/client";
import { RejectDialog } from "../components/RejectDialog";
import { Shortcuts } from "../components/Shortcuts";
import { BulkDisposition } from "../components/BulkDisposition";
import { TagChips, TagFilter } from "../components/CandidateTags";
import { rememberListAround } from "../candidateBrowse";
import { formatDate } from "../dates";
import "../recruiter-workspace.css";
import { useBlindReview } from "../blind";
import { Skeleton } from "../components/ui";
import { useLiveUpdates } from "../live";

interface Focus {
  column: number;
  card: number;
}

/** Days in one stage before a card is marked as stalled: the same line the
 * Overview and Reports draw (STALLED_DAYS in src/ats/api/routers/analytics.py). */
const STALLED_DAYS = 7;
/** Cards per stage on a first load, as the server pages them, and the most a reload asks for. */
const FIRST_PAGE = 50;
const MAX_PAGE = 1000;

export function Board({ jobId }: { jobId: string }) {
  return <BoardSession key={jobId} jobId={jobId} />;
}

function BoardSession({ jobId }: { jobId: string }) {
  const blind = useBlindReview();
  const [board, setBoard] = useState<BoardData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [focus, setFocus] = useState<Focus>({ column: 0, card: 0 });
  const [rejecting, setRejecting] = useState<BoardCard | null>(null);
  const [showHelp, setShowHelp] = useState(false);
  const [flash, setFlash] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const requestVersion = useRef(0);
  const [needsRefresh, setNeedsRefresh] = useState(false);
  // Narrow the board to people carrying one tag; empty shows everyone.
  const [params, setParams] = useSearchParams();
  const tagFilter = params.get("board_tag") ?? "";
  const query = params.get("board_q") ?? "";
  const waitingOnly = params.get("board_waiting") === "true";
  function changeFilters(changes: Record<string, string>, replace = false) {
    setParams(previous => { const next = new URLSearchParams(previous); for (const [key, value] of Object.entries(changes)) { if (value) next.set(key, value); else next.delete(key); } return next; }, { replace });
  }
  const setQuery = (value: string) => changeFilters({ board_q: value }, true);
  const setTagFilter = (value: string) => changeFilters({ board_tag: value });
  const [loadingStage, setLoadingStage] = useState<string | null>(null);
  const filtered = !!(tagFilter || query.trim() || waitingOnly);
  // The card in the air. Chrome hides the payload during dragover, so the drag
  // has to remember it somewhere; a ref, because the handlers need it the
  // instant the drag starts rather than after a render.
  const draggingRef = useRef<BoardCard | null>(null);
  // The same card again, for styling only. Separate from the ref because only a
  // render can fade it.
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dropColumn, setDropColumn] = useState<string | null>(null);
  const boardRef = useRef<HTMLDivElement | null>(null);
  const edgeScroll = useRef({ speed: 0, frame: 0 });
  const focusedRef = useRef<HTMLLIElement | null>(null);
  const navigate = useNavigate();

  // The board as last rendered, so a reload after a change can ask for as many
  // cards per stage as were showing rather than dropping back to the first page.
  const shown = useRef<BoardData | null>(null);
  shown.current = board;

  /** Load the board; `pin` keeps that application in view wherever it now sits. */
  const load = useCallback(async (pin?: string) => {
    const version = ++requestVersion.current;
    try {
      const perStage = new Map<string, number>();
      for (const card of shown.current?.cards ?? []) {
        if (card.job_stage_id) perStage.set(card.job_stage_id, (perStage.get(card.job_stage_id) ?? 0) + 1);
      }
      const most = Math.max(0, ...perStage.values());
      const options = {
        query: query.trim(), tag_id: tagFilter, waiting_only: waitingOnly,
        ...(pin ? { pin } : {}),
        ...(most > FIRST_PAGE ? { limit: Math.min(most, MAX_PAGE) } : {}),
      };
      const result = query.trim() || tagFilter || waitingOnly || pin || most > FIRST_PAGE
        ? await api.board(jobId, options) : await api.board(jobId);
      if (version !== requestVersion.current) return false;
      setBoard(result);
      setError(null);
      setNeedsRefresh(false);
      return true;
    } catch (caught) {
      if (version !== requestVersion.current) return false;
      setNeedsRefresh(true);
      setError(errorMessage(caught, "Could not load the board."));
      return false;
    }
  }, [jobId, query, tagFilter, waitingOnly]);
  // Someone else moved, added or changed an application on this job (0130).
  useLiveUpdates((event) => event.job === jobId && (event.kind === "application" || event.kind === "interview"), () => void load());

  useEffect(() => {
    const timer = window.setTimeout(() => { void load(); }, query.trim() ? 250 : 0);
    return () => { window.clearTimeout(timer); requestVersion.current++; };
  }, [load, query]);

  async function loadMore(stageId: string) {
    if (!board || inFlight.current || needsRefresh) return;
    const version = requestVersion.current;
    inFlight.current = true;
    setBusy(true);
    setLoadingStage(stageId);
    try {
      // Where the last page stopped, not how many cards are held: a count
      // skips or repeats people when colleagues move cards in between.
      const after = board.next_after?.[stageId];
      if (!after) return;
      const page = await api.board(jobId, {
        stage_id: stageId, after,
        query: query.trim(), tag_id: tagFilter, waiting_only: waitingOnly,
      });
      if (version !== requestVersion.current) return;
      setBoard(current => {
        if (!current) return current;
        const ids = new Set(current.cards.map(card => card.application_id));
        const nextAfter = { ...current.next_after };
        delete nextAfter[stageId];
        if (page.next_after?.[stageId]) nextAfter[stageId] = page.next_after[stageId];
        return { ...current,
          cards: [...current.cards, ...page.cards.filter(card => !ids.has(card.application_id))],
          remaining: { ...current.remaining, [stageId]: page.remaining?.[stageId] ?? 0 },
          next_after: nextAfter };
      });
      setError(null);
    } catch (caught) {
      if (version === requestVersion.current) setError(errorMessage(caught, "Could not load more candidates."));
    } finally {
      inFlight.current = false;
      setBusy(false);
      setLoadingStage(null);
    }
  }

  /** The cards the tag filter lets through. */
  const visible = useMemo(() => {
    if (!board) return [];
    const term = query.trim().toLocaleLowerCase();
    return board.cards.filter((card) =>
      (!tagFilter || card.tags?.some((tag) => tag.id === tagFilter)) &&
      (!term || blind.name(card.candidate_id, card.candidate_name).toLocaleLowerCase().includes(term)) &&
      (!waitingOnly || (card.days_in_stage ?? 0) > STALLED_DAYS));
  }, [board, tagFilter, query, waitingOnly]);

  /** Every tag on the board, for the filter. */
  const boardTags = useMemo(() => {
    const found = new Map<string, { id: string; name: string }>();
    for (const tag of board?.available_tags ?? []) found.set(tag.id, tag);
    for (const card of board?.cards ?? []) for (const tag of card.tags ?? []) found.set(tag.id, tag);
    return [...found.values()].sort((a, b) => a.name.localeCompare(b.name));
  }, [board]);

  /** Cards grouped by stage, in column order. */
  const columns = useMemo(() => {
    if (!board) return [];
    return board.columns.map((column) => ({
      ...column,
      cards: visible.filter((card) => card.job_stage_id === column.job_stage_id),
    }));
  }, [board, visible]);

  const current = columns[focus.column];
  const focusedCard = current?.cards[focus.card] ?? null;
  const canManage = board?.can_manage ?? false;
  // The stage the dragged card left, so its column can recede while it is away.
  const draggedFrom =
    board?.cards.find((card) => card.application_id === draggingId)?.job_stage_id ?? null;

  // Keep the focused card on screen when moving by keyboard.
  useEffect(() => {
    focusedRef.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [focus]);

  const announce = useCallback((message: string) => {
    setFlash(message);
    window.setTimeout(() => setFlash(null), 2500);
  }, []);

  /** Move a card between columns in local state, returning how to undo it. */
  const moveLocally = useCallback(
    (applicationId: string, toStageId: string | null) => {
      const index = board?.cards.findIndex((c) => c.application_id === applicationId) ?? -1;
      const original = board?.cards[index];
      if (!original) return () => {};
      setBoard((previous) => {
        if (!previous) return previous;
        const cards =
          toStageId === null
            ? previous.cards.filter((c) => c.application_id !== applicationId)
            : previous.cards.map((c) =>
                c.application_id === applicationId ? { ...c, job_stage_id: toStageId } : c,
              );
        const columns = previous.columns.map(column => ({ ...column,
          applications: Math.max(0, column.applications
            - Number(column.job_stage_id === original.job_stage_id)
            + Number(column.job_stage_id === toStageId)),
        }));
        return { ...previous, cards, columns };
      });
      return () => setBoard((previous) => {
        if (!previous) return previous;
        const cards = previous.cards.filter((c) => c.application_id !== applicationId);
        cards.splice(index, 0, original);
        const columns = previous.columns.map(column => ({ ...column,
          applications: Math.max(0, column.applications
            + Number(column.job_stage_id === original.job_stage_id)
            - Number(column.job_stage_id === toStageId)),
        }));
        return { ...previous, cards, columns };
      });
    },
    [board],
  );

  /** Stop any edge scroll and forget the drag. */
  const endDrag = useCallback(() => {
    draggingRef.current = null;
    setDraggingId(null);
    setDropColumn(null);
    cancelAnimationFrame(edgeScroll.current.frame);
    edgeScroll.current = { speed: 0, frame: 0 };
  }, []);

  /**
   * Scroll the board when a card is dragged near its edge. Six stages do not fit
   * on a laptop, and a column you cannot see is a column you cannot drop on.
   *
   * The speed is set from the pointer but applied by a frame loop, because
   * dragover arrives at whatever rate the pointer moves and scrolling on that
   * rhythm judders. The loop stops itself once the pointer leaves the edge.
   */
  const scrollToward = useCallback((clientX: number) => {
    const board = boardRef.current;
    if (!board || !draggingRef.current) return;
    const EDGE = 90;
    const MOST = 16;
    const box = board.getBoundingClientRect();
    const intoLeft = EDGE - (clientX - box.left);
    const intoRight = EDGE - (box.right - clientX);
    edgeScroll.current.speed =
      intoLeft > 0 ? -Math.ceil((Math.min(intoLeft, EDGE) / EDGE) * MOST)
      : intoRight > 0 ? Math.ceil((Math.min(intoRight, EDGE) / EDGE) * MOST)
      : 0;
    if (!edgeScroll.current.speed || edgeScroll.current.frame) return;
    const step = () => {
      const surface = boardRef.current;
      if (!surface || !edgeScroll.current.speed) {
        edgeScroll.current.frame = 0;
        return;
      }
      const was = surface.scrollLeft;
      surface.scrollLeft += edgeScroll.current.speed;
      // Stop at the end of the board. Without this the loop keeps asking for
      // frames forever against a scroll position that cannot move, and a drag
      // abandoned at the edge leaves it asking for the life of the page.
      if (surface.scrollLeft === was) {
        edgeScroll.current.frame = 0;
        return;
      }
      edgeScroll.current.frame = requestAnimationFrame(step);
    };
    edgeScroll.current.frame = requestAnimationFrame(step);
  }, []);

  // A drag abandoned by unmounting would otherwise leave the loop running.
  useEffect(() => () => cancelAnimationFrame(edgeScroll.current.frame), []);

  /**
   * Move one card to one stage. Every stage change goes through here, whether
   * the recruiter pressed a key or dropped the card with the mouse, so both
   * get the same optimistic move, the same rollback and the same message.
   *
   * One call covers three outcomes: the database rewrites an advance into a
   * stage of kind 'hired' as a hire, so moving forward, moving back and hiring
   * are all this request.
   */
  const moveTo = useCallback(
    async (card: BoardCard, target: StageColumn) => {
      if (inFlight.current || needsRefresh) return;
      // The database refuses a move to the stage the card already sits in, and
      // the recruiter has not asked for anything, so spend no request on it.
      if (target.job_stage_id === card.job_stage_id) return;
      inFlight.current = true;
      setBusy(true);
      setError(null);
      const undo = moveLocally(card.application_id, target.job_stage_id);
      try {
        const result = await api.advance(card.application_id, target.job_stage_id);
        if (result.status === "hired") moveLocally(card.application_id, null);
        announce(result.status === "hired" ? "Hire recorded." : `Moved to ${target.stage_name}.`);
        if (!await load(card.application_id)) setError("Change saved. Refresh the board before making another change.");
      } catch (caught) {
        undo();
        await load();
        setError(errorMessage(caught, "Could not move the card."));
      } finally {
        inFlight.current = false;
        setBusy(false);
      }
    },
    [announce, moveLocally, load, needsRefresh],
  );

  const advance = useCallback(async () => {
    if (!focusedCard || !current) return;
    const next = columns[focus.column + 1];
    if (!next) {
      announce("Already at the last stage.");
      return;
    }
    await moveTo(focusedCard, next);
  }, [announce, columns, current, focus.column, focusedCard, moveTo]);

  /**
   * Move the focused card one stage left or right: the keyboard's drag. Dragging
   * is the only way to send someone back a stage, and this screen's promise is
   * that the keyboard reaches everything the mouse does.
   */
  const nudge = useCallback(
    async (offset: -1 | 1) => {
      if (!focusedCard) return;
      const target = columns[focus.column + offset];
      if (!target) {
        announce(offset === 1 ? "Already at the last stage." : "Already at the first stage.");
        return;
      }
      await moveTo(focusedCard, target);
    },
    [announce, columns, focus.column, focusedCard, moveTo],
  );

  const confirmReject = useCallback(
    async (reasonCodeId: string, note: string) => {
      const card = rejecting;
      if (!card || inFlight.current || needsRefresh) return;
      inFlight.current = true;
      setBusy(true);
      setError(null);
      setRejecting(null);
      const undo = moveLocally(card.application_id, null);
      try {
        await api.reject(card.application_id, reasonCodeId, note);
        announce(`Rejected ${blind.name(card.candidate_id, card.candidate_name)}.`);
        if (!await load()) setError("Rejection saved. Refresh the board before making another change.");
      } catch (caught) {
        undo();
        await load();
        // A refusal here is the domain working. Show what it said.
        const message =
          caught instanceof ApiError ? caught.message : "Could not record the rejection.";
        setError(message);
      } finally {
        inFlight.current = false;
        setBusy(false);
      }
    },
    [announce, moveLocally, rejecting, load, needsRefresh],
  );

  // One place for the keyboard, disabled whenever an overlay owns the keys.
  useEffect(() => {
    if (rejecting || showHelp) return;

    function onKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (target && (["INPUT", "TEXTAREA", "SELECT", "BUTTON", "A"].includes(target.tagName)
          || target.isContentEditable)) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      // Someone who can only view the pipeline keeps navigation and loses the
      // keys that would move a candidate, rather than pressing them to be refused.
      const moves = ["H", "L", "Enter", "a", "r"].includes(event.key)
        || (event.shiftKey && ["ArrowLeft", "ArrowRight", "h", "l"].includes(event.key));
      if (moves && !canManage) return;

      const column = columns[focus.column];
      switch (event.key) {
        case "j":
        case "ArrowDown":
          event.preventDefault();
          setFocus((f) => ({
            ...f,
            card: Math.min(f.card + 1, Math.max((column?.cards.length ?? 1) - 1, 0)),
          }));
          break;
        case "k":
        case "ArrowUp":
          event.preventDefault();
          setFocus((f) => ({ ...f, card: Math.max(f.card - 1, 0) }));
          break;
        case "H":
          event.preventDefault();
          void nudge(-1);
          break;
        case "L":
          event.preventDefault();
          void nudge(1);
          break;
        case "h":
        case "ArrowLeft":
          event.preventDefault();
          // Shift turns navigation into a move, which is the keyboard's drag.
          if (event.shiftKey) void nudge(-1);
          else setFocus((f) => ({ column: Math.max(f.column - 1, 0), card: 0 }));
          break;
        case "l":
        case "ArrowRight":
          event.preventDefault();
          if (event.shiftKey) {
            void nudge(1);
            break;
          }
          setFocus((f) => ({
            column: Math.min(f.column + 1, Math.max(columns.length - 1, 0)),
            card: 0,
          }));
          break;
        case "Enter":
        case "a":
          event.preventDefault();
          void advance();
          break;
        case "r":
          event.preventDefault();
          if (focusedCard && !inFlight.current && !needsRefresh) setRejecting(focusedCard);
          break;
        case "o":
          event.preventDefault();
          if (focusedCard) {
            // As a click on the card's name would: the column becomes the list to step through.
            const link = document.querySelector(`.board a[href="/candidates/${focusedCard.candidate_id}"]`);
            if (link) rememberListAround(link, window.location.pathname + window.location.search);
            navigate(`/candidates/${focusedCard.candidate_id}`);
          }
          break;
        case "?":
          event.preventDefault();
          setShowHelp(true);
          break;
        default:
          break;
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [advance, canManage, columns, focus.column, focusedCard, navigate, nudge, rejecting, showHelp, needsRefresh]);

  if (error && !board) return <div><p className="error">{error}</p>
    <button onClick={() => void load()}>Refresh board</button></div>;
  if (!board) return <Skeleton label="Loading the board…" shape="columns" count={4} />;

  return (
    <div className="board-wrapper">
      <SavedWorkspaceViews scope={`pipeline:${jobId}`} />
      <div className="recruiter-filters" aria-label="Filter pipeline">
        <label className="recruiter-search">Find a candidate
          <input type="search" placeholder="Search by name" value={query}
            onChange={event => { setQuery(event.target.value); setFocus({ column: 0, card: 0 }); }} />
        </label>
        <button className="secondary" aria-pressed={waitingOnly}
          onClick={() => { changeFilters({ board_waiting: waitingOnly ? "" : "true" }); setFocus({ column: 0, card: 0 }); }}>
          Waiting over {STALLED_DAYS} days
        </button>
        {filtered && <button className="link" onClick={() => { changeFilters({ board_q: "", board_tag: "", board_waiting: "" }); setFocus({ column: 0, card: 0 }); }}>Clear filters</button>}
        <span className="muted" role="status">{visible.length} of {board.cards.length} candidates</span>
      </div>
      {filtered && visible.length === 0 && <p className="recruiter-no-results">No candidates match these filters. Clear filters to see the full pipeline.</p>}
      <div className="board-toolbar">
        <span className="muted">
          {filtered ? `${visible.length} of ${board.cards.length}` : board.cards.length} active<span className="keys-hint"> · press <kbd>?</kbd> for keys</span>
        </span>
        <TagFilter tags={boardTags} value={tagFilter}
          onChange={(tagId) => { setTagFilter(tagId); setFocus({ column: 0, card: 0 }); }} />
        {canManage ? <>
          {/* In the toolbar while closed; opened, it takes a row of its own. */}
          <BulkDisposition board={filtered ? { ...board, cards: visible } : board} disabled={busy || needsRefresh}
            onBusy={value => { inFlight.current = value; setBusy(value); }} onSaved={load} />
          {/* They act on the card picked on the board, so they show once there is one. */}
          {focusedCard && <>
            <button disabled={busy || needsRefresh} onClick={() => void advance()}>
              Advance</button>
            <button className="danger-button" disabled={busy || needsRefresh}
              onClick={() => setRejecting(focusedCard)}>Reject</button>
          </>}
        </> : <span className="muted">View only: you can follow this pipeline but not move candidates.</span>}
        {needsRefresh && <button disabled={busy} onClick={() => void load()}>Refresh board</button>}
        {flash && <span className="flash" role="status">{flash}</span>}
        {error && (
          <span className="error" onClick={() => setError(null)} role="alert">
            {error} (dismiss)
          </span>
        )}
      </div>

      <div
        className="board"
        ref={boardRef}
        // No preventDefault here: this listens so the board can scroll, and
        // allowing a drop would make the gaps between columns look droppable.
        onDragOver={(event) => scrollToward(event.clientX)}
      >
        {columns.map((column, columnIndex) => (
          <section
            key={column.job_stage_id}
            className={[
              "column",
              columnIndex === focus.column ? "focused-column" : "",
              dropColumn === column.job_stage_id ? "drop-target" : "",
              draggedFrom === column.job_stage_id ? "drag-origin" : "",
            ].filter(Boolean).join(" ")}
            // dragenter fires when the pointer crosses into the column, which is
            // exactly when the highlight should change. dragover would work too,
            // firing this on every pointer move for the same answer.
            onDragEnter={() => {
              if (!draggingRef.current) return;
              setDropColumn((current) =>
                current === column.job_stage_id ? current : column.job_stage_id,
              );
            }}
            // Without preventDefault the browser refuses the drop entirely, so
            // this has to stay on dragover. It touches no state.
            onDragOver={(event) => {
              const card = draggingRef.current;
              if (!card) return;
              event.preventDefault();
              event.dataTransfer.dropEffect =
                card.job_stage_id === column.job_stage_id ? "none" : "move";
            }}
            // relatedTarget is where the pointer went. Ignore a move onto one of
            // this column's own cards, or the highlight flickers card by card.
            onDragLeave={(event) => {
              const to = event.relatedTarget as Node | null;
              if (to && event.currentTarget.contains(to)) return;
              setDropColumn((current) =>
                current === column.job_stage_id ? null : current,
              );
            }}
            onDrop={(event) => {
              event.preventDefault();
              const card = draggingRef.current;
              endDrag();
              if (card) void moveTo(card, column);
            }}
          >
            <header>
              <h2>{column.stage_name}</h2>
              <span className="count">{filtered ? column.cards.length + (board.remaining?.[column.job_stage_id] ?? 0) : column.applications}</span>
              {/* Worth a line only once someone has been there a day: "avg 0d · oldest 0d" says nothing. */}
              {!filtered && column.cards.length > 0 && column.avg_days_in_stage !== null
                && (column.oldest_days_in_stage ?? column.avg_days_in_stage) >= 1 && (
                <span className="muted stage-age">
                  avg {Math.round(column.avg_days_in_stage)}d
                  {column.oldest_days_in_stage !== null && ` · oldest ${Math.floor(column.oldest_days_in_stage)}d`}
                </span>
              )}
            </header>

            <ul data-candidate-list={column.stage_name}>
              {column.cards.map((card, cardIndex) => {
                const isFocused =
                  columnIndex === focus.column && cardIndex === focus.card;
                return (
                  <li
                    key={card.application_id}
                    ref={isFocused ? focusedRef : null}
                    className={[
                      "card",
                      isFocused ? "focused" : "",
                      draggingId === card.application_id ? "dragging" : "",
                    ].filter(Boolean).join(" ")}
                    onClick={() => setFocus({ column: columnIndex, card: cardIndex })}
                    // Stale board only. A card stays draggable during a request,
                    // because moveTo already refuses a second one and dropping
                    // the attribute took the grab cursor off every card on the
                    // board for the length of every drop.
                    draggable={canManage && !needsRefresh}
                    onDragStart={(event) => {
                      setFocus({ column: columnIndex, card: cardIndex });
                      draggingRef.current = card;
                      event.dataTransfer.effectAllowed = "move";
                      // Firefox starts no drag at all without a payload.
                      event.dataTransfer.setData("text/plain", card.application_id);
                      // Measured: the class has not reached the card by the
                      // time this handler returns, which is the earliest Chrome
                      // photographs it for the floating drag image. Deferring by
                      // a frame to be sure of that only bought a fade that never
                      // arrives in a tab which is not painting.
                      setDraggingId(card.application_id);
                    }}
                    onDragEnd={endDrag}
                  >
                    <div className="card-head">
                      <Link
                        to={`/candidates/${card.candidate_id}`}
                        onClick={(event) => event.stopPropagation()}
                        draggable={false}
                        title={blind.hidden(card.candidate_id) ? undefined : card.candidate_name ?? undefined}
                      >
                        {blind.name(card.candidate_id, card.candidate_name)}
                      </Link>
                      <CardAge days={card.days_in_stage} appliedAt={card.applied_at} />
                    </div>
                    {(card.referred || !!card.unmet_requirements || !!card.tags?.length) && (
                      <div className="card-tags">
                        <TagChips tags={card.tags} limit={2} />
                        {card.referred && <span className="badge-quiet referral-badge">Referral</span>}
                        {!!card.unmet_requirements && (
                          <span className="badge-quiet requirement-badge" title="Application answers that do not meet the role's requirements, for you to review">
                            {card.unmet_requirements} requirement{card.unmet_requirements === 1 ? "" : "s"} not met
                          </span>
                        )}
                      </div>
                    )}
                  </li>
                );
              })}
              {column.cards.length === 0 && <li className="empty muted">Empty</li>}
            </ul>
            {!!board.remaining?.[column.job_stage_id] && <button className="secondary"
              disabled={busy || needsRefresh} onClick={() => void loadMore(column.job_stage_id)}>
              {loadingStage === column.job_stage_id ? "Loading…" : `Load more (${board.remaining[column.job_stage_id]} remaining)`}
            </button>}
          </section>
        ))}
      </div>

      {rejecting && (
        <RejectDialog
          candidate={rejecting.candidate_name ?? "this candidate"}
          onCancel={() => setRejecting(null)}
          onConfirm={confirmReject}
        />
      )}
      {showHelp && <Shortcuts onClose={() => setShowHelp(false)} />}
    </div>
  );
}

/** Time in the current stage, short enough to sit beside the name, and marked
 * once it passes the stalled line so a waiting card stands out in a full column. */
function CardAge({ days, appliedAt }: { days: number | null | undefined; appliedAt: string }) {
  const applied = `Applied ${formatDate(appliedAt)}`;
  if (days === null || days === undefined) {
    return <span className="card-age" title={applied}>new</span>;
  }
  const whole = Math.floor(days);
  // Under a day in the stage is the ordinary case, so it says nothing beside the name.
  if (whole < 1) return <span className="sr-only" title={applied}>In this stage since today</span>;
  // Over the line, as the Overview counts "waiting over 7 days".
  const stalled = days > STALLED_DAYS;
  return (
    <span className={stalled ? "card-age stalled" : "card-age"}
      title={`${whole} day${whole === 1 ? "" : "s"} in this stage${stalled ? ", stalled" : ""} · ${applied}`}>
      <span aria-hidden="true">{whole}d</span>
      <span className="sr-only">{whole} day{whole === 1 ? "" : "s"} in stage{stalled ? ", stalled" : ""}</span>
    </span>
  );
}
