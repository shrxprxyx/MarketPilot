import { act, render, screen, within } from "@testing-library/react";
import { StrategyCalendar } from "@/components/strategy/strategy-calendar";
import { ApiError } from "@/lib/api/problem";

// jsdom cannot drag, so dnd-kit is replaced by a stand-in that records what the calendar
// registers and lets a test end a drag where it likes. The real drag runs in Playwright.
type DragEnd = { active: { id: string }; over: { id: string } | null };
let onDragStart: ((e: { active: { id: string } }) => void) | undefined;
let onDragEnd: ((e: DragEnd) => void) | undefined;
let accessibility: { screenReaderInstructions: { draggable: string } } | undefined;
const draggables: { id: string; disabled: boolean }[] = [];
const droppables: string[] = [];
vi.mock("@dnd-kit/core", () => ({
  DndContext: (p: {
    children: React.ReactNode;
    onDragStart: typeof onDragStart;
    onDragEnd: typeof onDragEnd;
    accessibility: typeof accessibility;
  }) => {
    onDragStart = p.onDragStart;
    onDragEnd = p.onDragEnd;
    accessibility = p.accessibility;
    return <>{p.children}</>;
  },
  DragOverlay: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="overlay">{children}</div>
  ),
  PointerSensor: class {},
  useSensor: () => ({}),
  useSensors: () => [],
  useDraggable: (a: { id: string; disabled: boolean }) => {
    draggables.push(a);
    return { attributes: {}, listeners: {}, setNodeRef: () => {}, isDragging: false };
  },
  useDroppable: (a: { id: string }) => {
    droppables.push(a.id);
    return { setNodeRef: () => {}, isOver: false };
  },
}));

const item = (over = {}) => ({
  id: "i1",
  strategy_id: "s1",
  position: 0,
  publish_date: "2026-12-03",
  channel: "blog",
  format: "post",
  topic: "Cold brew",
  target_keyword: "k",
  call_to_action: "c",
  funnel_stage: "awareness",
  status: "planned",
  ...over,
});

const update = vi.fn();
vi.mock("@/lib/queries/strategy-items", async (orig) => ({
  ...(await orig<typeof import("@/lib/queries/strategy-items")>()),
  useStrategyCalendar: () => ({ data: [item()], isLoading: false, isError: false }),
  useUpdateCalendarItem: () => ({
    mutateAsync: (...a: unknown[]) => update(...a),
    isPending: false,
  }),
}));

beforeEach(() => {
  update.mockReset();
  draggables.length = 0;
  droppables.length = 0;
});

const view = (canEdit = true) =>
  render(<StrategyCalendar strategyId="s1" clientId="c1" month="2026-12" canEdit={canEdit} />);
const drop = (id: string, over: string | null) =>
  act(async () => {
    onDragEnd?.({ active: { id }, over: over ? { id: over } : null });
  });

describe("dragging an item to another day", () => {
  it("makes every day of the month a drop target, named by its date", () => {
    view();
    const days = [...new Set(droppables)];
    expect(days).toHaveLength(31);
    expect(days[0]).toBe("2026-12-01");
    expect(days[30]).toBe("2026-12-31");
  });

  it("lets an editor drag items, and nobody else", () => {
    view(true);
    expect(draggables.at(-1)).toEqual({ id: "i1", disabled: false });
    draggables.length = 0;
    view(false);
    expect(draggables.at(-1)).toEqual({ id: "i1", disabled: true });
  });

  it("moves the item to the day it is dropped on, sending only the date", async () => {
    update.mockResolvedValue({});
    view();
    await drop("i1", "2026-12-10");
    expect(update).toHaveBeenCalledWith({ id: "i1", patch: { publish_date: "2026-12-10" } });
  });

  it("does nothing when dropped on its own day, outside any day, or for an unknown item", async () => {
    view();
    await drop("i1", "2026-12-03");
    await drop("i1", null);
    await drop("nope", "2026-12-10");
    expect(update).not.toHaveBeenCalled();
  });

  it("shows the server's reason when the move is refused", async () => {
    update.mockRejectedValue(new ApiError(409, "Conflict", "This version was superseded."));
    view();
    await drop("i1", "2026-12-10");
    expect(screen.getByRole("alert")).toHaveTextContent("This version was superseded.");
  });

  it("explains an unexpected failure, then clears the message on the next move", async () => {
    update.mockRejectedValueOnce(new Error("network"));
    update.mockResolvedValueOnce({});
    view();
    await drop("i1", "2026-12-10");
    expect(screen.getByRole("alert")).toHaveTextContent("Could not move the item");
    await drop("i1", "2026-12-11");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the item being dragged above the grid", async () => {
    view();
    expect(within(screen.getByTestId("overlay")).queryByText("Cold brew")).not.toBeInTheDocument();
    await act(async () => onDragStart?.({ active: { id: "i1" } }));
    expect(within(screen.getByTestId("overlay")).getByText(/Cold brew/)).toBeInTheDocument();
    await drop("i1", null); // dropping clears it
    expect(within(screen.getByTestId("overlay")).queryByText("Cold brew")).not.toBeInTheDocument();
  });
});

describe("what assistive technology is told", () => {
  it("describes the keyboard route, not a keyboard drag that does not exist", () => {
    view();
    const text = accessibility?.screenReaderInstructions.draggable ?? "";
    expect(text).toMatch(/press Enter to open it and change its date/);
    expect(text).not.toMatch(/space/i);
  });

  it("hints at dragging only to people who can", () => {
    const { unmount } = view(true);
    expect(screen.getByText(/drag an item to another day/i)).toBeInTheDocument();
    unmount();
    view(false);
    expect(screen.queryByText(/drag an item to another day/i)).not.toBeInTheDocument();
  });
});
