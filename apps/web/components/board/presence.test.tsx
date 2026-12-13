import { render, screen } from "@testing-library/react";
import { Presence } from "@/components/board/presence";

const people = [
  { user_id: "1", name: "ann", viewing: "board" },
  { user_id: "2", name: "bo", viewing: "board" },
];

it.each([
  ["live", "Live"],
  ["reconnecting", "Reconnecting"],
  ["off", "Live updates are off"],
] as const)("says %s in words, not only colour", (status, text) => {
  render(<Presence status={status} users={[]} />);
  expect(screen.getByText(text)).toBeInTheDocument();
});

it("lists the others by name and leaves out the user", () => {
  render(<Presence status="live" users={people} selfName="ann" />);
  const list = screen.getByRole("list", { name: "Also on the board" });
  expect(list).toHaveTextContent("bo");
  expect(list).not.toHaveTextContent("ann");
});

it("shows no list when nobody else is here", () => {
  render(<Presence status="live" users={people.slice(0, 1)} selfName="ann" />);
  expect(screen.queryByRole("list")).not.toBeInTheDocument();
});
