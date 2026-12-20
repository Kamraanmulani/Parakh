import type { Metadata } from "next";
import type { ReactNode } from "react";
import { transportLabel } from "@transport";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Parakh · AI voice interviewer", template: "%s · Parakh" },
  referrer: "no-referrer",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="app">
        <a href="#main" className="skip sr">
          Skip to content
        </a>
        {transportLabel && (
          <p role="note" className="fixture">
            {transportLabel}
          </p>
        )}
        {children}
      </body>
    </html>
  );
}
