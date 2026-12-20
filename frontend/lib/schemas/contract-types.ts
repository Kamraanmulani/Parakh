// Compile-time drift check between the Zod schemas and the generated contract types.
import type { z } from "zod";
import type { components, operations } from "@/generated/api";
import type * as s from "./http";

type Contract = components["schemas"];
type Mutual<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;
type Assert<T extends true> = T;

type Body<Op extends keyof operations, Code extends number> =
  operations[Op]["responses"] extends Record<Code, { content: { "application/json": infer B } }> ? B : never;
type Ok<Op extends keyof operations> = Body<Op, 200> | Body<Op, 201> | Body<Op, 202>;

type Responses = typeof s.responses;
type Checked = { [K in keyof Responses]: Responses[K] extends z.ZodType ? Mutual<z.infer<Responses[K]>, Ok<K>> : true };
type Drifted = { [K in keyof Checked]: Checked[K] extends true ? never : K }[keyof Checked];

export type ResponsesMatch = Assert<Mutual<Drifted, never>>;
export type RequestsMatch = [
  Assert<Mutual<z.infer<typeof s.ApiErrorBody>, Contract["Error"]>>,
  Assert<Mutual<z.infer<typeof s.Login>, Contract["Login"]>>,
  Assert<Mutual<z.infer<typeof s.Logout>, Contract["Logout"]>>,
  Assert<Mutual<z.infer<typeof s.RoleInput>, Contract["RoleInput"]>>,
  Assert<Mutual<z.infer<typeof s.InvitationInput>, Contract["InvitationInput"]>>,
  Assert<Mutual<z.infer<typeof s.Exchange>, Contract["Exchange"]>>,
  Assert<Mutual<z.infer<typeof s.ConsentInput>, Contract["ConsentInput"]>>,
  Assert<Mutual<z.infer<typeof s.TicketInput>, Contract["TicketInput"]>>,
  Assert<Mutual<z.infer<typeof s.Finish>, Contract["Finish"]>>,
  Assert<Mutual<z.infer<typeof s.DecisionInput>, Contract["DecisionInput"]>>,
];
