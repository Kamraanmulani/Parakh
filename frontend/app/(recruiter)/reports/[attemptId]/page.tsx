import type { Metadata } from "next";
import Report from "./report";

export const metadata: Metadata = { title: "Report" };

export default async function Page({ params }: { params: Promise<{ attemptId: string }> }) {
  return <Report attemptId={(await params).attemptId} />;
}
