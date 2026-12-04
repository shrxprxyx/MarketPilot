import { Suspense } from "react";
import { BoardPage } from "@/components/board/board-page";

export const metadata = { title: "Board · MarketPilot" };

// The session gate renders only a skeleton until the client restores the session, so the
// page is never rendered during the dev-time instant-navigation check. Opt out explicitly.
export const instant = false;

export default function Page() {
  // The filters are read from the address, which needs a Suspense boundary.
  return (
    <Suspense>
      <BoardPage />
    </Suspense>
  );
}
