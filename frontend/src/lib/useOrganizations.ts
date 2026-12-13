import { useQuery } from "@tanstack/react-query";
import { organizationsApi, type Organization } from "@/api/organizations";
import { useAuth } from "@/contexts/AuthContext";
import { isSuperadmin } from "@/lib/roles";

/**
 * Organizations, for a superadmin only (nobody else may list them).
 * `multi` is true when there is more than the Default one: single-org installs show no org UI.
 */
export function useOrganizations(): { orgs: Organization[]; multi: boolean; superadmin: boolean } {
  const { user } = useAuth();
  const superadmin = isSuperadmin(user);
  const { data } = useQuery({
    queryKey: ["organizations"],
    queryFn: () => organizationsApi.list().then((r) => r.data),
    enabled: superadmin,
    staleTime: 60_000,
  });
  const orgs = superadmin ? (data ?? []) : [];
  return { orgs, multi: orgs.length > 1, superadmin };
}
