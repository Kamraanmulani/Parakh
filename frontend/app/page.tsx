import { redirect } from "next/navigation";

// No landing screen: sign-in sends an authenticated recruiter on to the dashboard.
export default function Home() {
  redirect("/login");
}
