import { useTranslation } from "react-i18next";
import { DnsCard } from "@/pages/gateways/GatewaysPage";

/** Redes → DNS: internal names and per-domain forwarding (split DNS). */
export function DnsPage() {
  const { t } = useTranslation();
  return (
    <div className="space-y-6 pb-16">
      <header>
        <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("pages.dns.title")}</h1>
        <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("pages.dns.intro")}</p>
      </header>
      <DnsCard />
    </div>
  );
}
