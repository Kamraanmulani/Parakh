import type { Metadata } from "next";
import RoleEditor from "./role-editor";

export const metadata: Metadata = { title: "Create role" };

export default async function Page({ searchParams }: { searchParams: Promise<{ copy?: string }> }) {
  const { copy } = await searchParams;
  return <RoleEditor copyOf={typeof copy === "string" ? copy : null} />;
}
