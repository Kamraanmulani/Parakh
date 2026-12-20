import { NavLink, Shell } from "@/components/shell";

export default function NotFound() {
  return (
    <Shell width="narrow" nav={<NavLink href="/architecture">How it works: Architecture</NavLink>}>
      <h1 className="h1">Page not found</h1>
      <p>Check the address, or reopen the link you were given.</p>
    </Shell>
  );
}
