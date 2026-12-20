import type { Metadata } from "next";
import Room from "./room";

export const metadata: Metadata = { title: "Interview" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  return <Room id={(await params).id} />;
}
