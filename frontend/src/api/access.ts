import client from "./client";
import type { AccessChange, AccessCheckResult, AccessMatrix, Enforcement } from "@/types/access";

export const accessApi = {
  matrix: () => client.get<AccessMatrix>("/access/matrix"),
  apply: (changes: AccessChange[]) => client.post<AccessMatrix>("/access/changes", { changes }),
  check: (peer_id: number, ip: string) => client.post<AccessCheckResult>("/access/check", { peer_id, ip }),
  enforcement: () => client.get<Enforcement>("/access/enforcement"),
};
