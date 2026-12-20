import type { Metadata } from "next";
import { NavLink, Shell } from "@/components/shell";
import LoginForm from "./login-form";

export const metadata: Metadata = { title: "Sign in" };

export default async function Page({ searchParams }: { searchParams: Promise<{ expired?: string }> }) {
  const expired = (await searchParams).expired === "1";
  return (
    <Shell width="narrow" nav={<NavLink href="/architecture">How it works: Architecture</NavLink>}>
      <div>
        <h1 className="h1">Sign in</h1>
        <p className="tagline">Every score, backed by their words.</p>
        <p className="muted">For hiring teams who create roles and review interviews.</p>
      </div>
      <LoginForm expired={expired} />
      <section className="card f fc g2" aria-labelledby="invited">
        <h2 id="invited" className="h3">
          Candidates do not sign in
        </h2>
        <p className="sm">
          A reviewer creates an invitation for each candidate. It is a single-use link that expires within 24 hours.
          Candidates open the link, read the notice and choose to accept or decline. If your link does not work, ask the
          person who invited you.
        </p>
      </section>
    </Shell>
  );
}
