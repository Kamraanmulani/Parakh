import type { Metadata } from "next";
import Join from "./join";

export const metadata: Metadata = { title: "Join" };

// Opening a link must never redeem it: the client only reads the fragment until Join is pressed.
export default function Page() {
  return <Join />;
}
