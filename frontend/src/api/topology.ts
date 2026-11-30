import client from "./client";
import type { Topology } from "@/types/topology";

export const topologyApi = {
  get: () => client.get<Topology>("/topology"),
};
