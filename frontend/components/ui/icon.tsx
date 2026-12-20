import { cn } from "@/lib/utils";

/** Decorative mask icon from the design. Text beside it must carry the meaning. */
export function Icon({ name, size, className }: { name: string; size?: "sm" | "lg"; className?: string }) {
  return <i className={cn("ic", size, `i-${name}`, className)} aria-hidden="true" />;
}
