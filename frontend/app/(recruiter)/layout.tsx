import type { ReactNode } from "react";
import RecruiterShell from "./recruiter-shell";

export default function Layout({ children }: { children: ReactNode }) {
  return <RecruiterShell>{children}</RecruiterShell>;
}
