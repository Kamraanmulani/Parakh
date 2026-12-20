import type { Metadata } from "next";
import Dashboard from "./dashboard";

export const metadata: Metadata = { title: "Dashboard" };

export default async function Page({ searchParams }: { searchParams: Promise<{ role?: string }> }) {
  const { role } = await searchParams;
  return <Dashboard openRole={typeof role === "string" ? role : null} />;
}
