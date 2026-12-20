// The ".dev.tsx" extension is a page only under `next dev` (see next.config.ts).
import type { Metadata } from "next";
import Diagnostic from "./Diagnostic";

export const metadata: Metadata = { title: "Audio diagnostic (local)" };

export default function Page() {
  return (
    <div
      id="main"
      className="mx-auto max-w-3xl space-y-3 p-4 [&_a]:underline [&_button]:rounded-md [&_button]:border [&_button]:px-3 [&_button]:py-1 [&_button:disabled]:opacity-50 [&_select]:border [&_textarea]:w-full [&_textarea]:border"
    >
      <Diagnostic />
    </div>
  );
}
