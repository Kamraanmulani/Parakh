import type { Metadata } from "next";
import Receipt from "./receipt";

export const metadata: Metadata = { title: "Interview receipt" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  return <Receipt id={(await params).id} />;
}
