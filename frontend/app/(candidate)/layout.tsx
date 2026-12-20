import { UserRound } from "lucide-react";
import type { ReactNode } from "react";
import { Shell } from "@/components/shell";

// No recruiter navigation and no third-party scripts on candidate pages.
export default function Layout({ children }: { children: ReactNode }) {
  return (
    <Shell
      width="narrow"
      className="ui"
      actions={
        <span className="badge ai">
          <UserRound size={14} aria-hidden="true" />
          Candidate interview
        </span>
      }
    >
      {children}
      <p className="foot">Cannot take a voice interview? Ask the person who invited you for another way.</p>
    </Shell>
  );
}
