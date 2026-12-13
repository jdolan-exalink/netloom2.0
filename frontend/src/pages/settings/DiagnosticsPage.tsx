import { useState } from "react";
import { useTranslation } from "react-i18next";
import { speedTestApi } from "@/api/speedtest";
import { cn } from "@/lib/utils";
import { Gauge, RefreshCw, Zap } from "lucide-react";

// ─── Speed Test Tab ───────────────────────────────────────────────────────────

type TestPhase = "idle" | "ping" | "download" | "upload" | "done" | "error";
type TestMode = "full" | "ping" | "download" | "upload";

function SpeedTest() {
  const { t } = useTranslation();
  const [phase, setPhase] = useState<TestPhase>("idle");
  const [testMode, setTestMode] = useState<TestMode>("full");
  const [pingMs, setPingMs] = useState<number | null>(null);
  const [jitterMs, setJitterMs] = useState<number | null>(null);
  const [dlSpeed, setDlSpeed] = useState(0);
  const [ulSpeed, setUlSpeed] = useState(0);
  const [finalDl, setFinalDl] = useState(0);
  const [finalUl, setFinalUl] = useState(0);
  const [qualityScore, setQualityScore] = useState(0);
  const [qualityLabel, setQualityLabel] = useState("");
  const [gaugeValue, setGaugeValue] = useState(0);
  const [gaugeLabel, setGaugeLabel] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isRunning, setIsRunning] = useState(false);

  const getScoreColor = (score: number) => {
    if (score >= 90) return "text-success";
    if (score >= 75) return "text-primary";
    if (score >= 50) return "text-yellow-500";
    if (score >= 25) return "text-orange-500";
    return "text-danger";
  };

  const calcQuality = (p: number, d: number, u: number): [number, string] => {
    let s = 100;
    if (p <= 20) s -= 0;
    else if (p <= 50) s -= 10;
    else if (p <= 100) s -= 25;
    else if (p <= 200) s -= 40;
    else s -= 60;

    if (d >= 100) s -= 0;
    else if (d >= 50) s -= 5;
    else if (d >= 10) s -= 15;
    else if (d >= 1) s -= 25;
    else s -= 35;

    if (u >= 50) s -= 0;
    else if (u >= 20) s -= 5;
    else if (u >= 5) s -= 15;
    else if (u >= 1) s -= 25;
    else s -= 30;

    s = Math.max(0, Math.min(100, s));
    const label =
      s >= 90
        ? t("settings.speedTest.quality.excellent")
        : s >= 75
          ? t("settings.speedTest.quality.good")
          : s >= 50
            ? t("settings.speedTest.quality.fair")
            : s >= 25
              ? t("settings.speedTest.quality.poor")
              : t("settings.speedTest.quality.bad");
    return [s, label];
  };

  const runPing = async () => {
    setPhase("ping");
    const pings: number[] = [];
    for (let i = 0; i < 20; i++) {
      const t0 = performance.now();
      await speedTestApi.ping();
      const elapsed = performance.now() - t0;
      pings.push(elapsed);
      setPingMs(Math.round(pings.reduce((a, b) => a + b, 0) / pings.length * 10) / 10);
      setGaugeValue(Math.round(elapsed));
      setGaugeLabel(t("settings.speedTest.gauge.ping"));
    }
    if (pings.length > 1) {
      const mean = pings.reduce((a, b) => a + b, 0) / pings.length;
      const jitter = Math.sqrt(pings.reduce((s, v) => s + (v - mean) ** 2, 0) / pings.length);
      setJitterMs(Math.round(jitter * 10) / 10);
    }
    return pingMs ?? 0;
  };

  const runDownload = async () => {
    setPhase("download");
    setDlSpeed(0);
    const dlSizes = [10_000_000, 100_000_000];
    let bestDl = 0;
    for (const size of dlSizes) {
      const t0 = performance.now();
      const res = await speedTestApi.download(size);
      const elapsed = (performance.now() - t0) / 1000;
      const bytes = (res.data as ArrayBuffer).byteLength;
      const mbps = (bytes * 8) / elapsed / 1_000_000;
      if (mbps > bestDl) bestDl = mbps;
      setDlSpeed(Math.round(mbps * 10) / 10);
      setGaugeValue(Math.round(mbps));
      setGaugeLabel(t("settings.speedTest.gauge.download"));
    }
    setFinalDl(Math.round(bestDl * 10) / 10);
    return bestDl;
  };

  const runUpload = async () => {
    setPhase("upload");
    setUlSpeed(0);
    const ulSizes = [10_000_000, 100_000_000];
    let bestUl = 0;
    for (const size of ulSizes) {
      const data = new ArrayBuffer(size);
      const t0 = performance.now();
      await speedTestApi.upload(data);
      const elapsed = (performance.now() - t0) / 1000;
      const mbps = (size * 8) / elapsed / 1_000_000;
      if (mbps > bestUl) bestUl = mbps;
      setUlSpeed(Math.round(mbps * 10) / 10);
      setGaugeValue(Math.round(mbps));
      setGaugeLabel(t("settings.speedTest.gauge.upload"));
    }
    setFinalUl(Math.round(bestUl * 10) / 10);
    return bestUl;
  };

  const runTest = async () => {
    setIsRunning(true);
    setPingMs(null);
    setJitterMs(null);
    setDlSpeed(0);
    setUlSpeed(0);
    setFinalDl(0);
    setFinalUl(0);
    setGaugeValue(0);
    setGaugeLabel("");
    setError(null);

    try {
      if (testMode === "ping") {
        await runPing();
        setPhase("done");
        setGaugeValue(pingMs ?? 0);
        setGaugeLabel(t("settings.speedTest.gauge.pingMs"));
      } else if (testMode === "download") {
        const bestDl = await runDownload();
        setPhase("done");
        setGaugeValue(Math.round(bestDl));
        setGaugeLabel("Mbps");
      } else if (testMode === "upload") {
        const bestUl = await runUpload();
        setPhase("done");
        setGaugeValue(Math.round(bestUl));
        setGaugeLabel("Mbps");
      } else {
        const p = await runPing();
        const d = await runDownload();
        const u = await runUpload();
        const [score, label] = calcQuality(p, d, u);
        setPhase("done");
        setQualityScore(score);
        setQualityLabel(label);
        setGaugeValue(score);
        setGaugeLabel(label);
      }
    } catch {
      setPhase("error");
      setError(t("settings.speedTest.error"));
    } finally {
      setIsRunning(false);
    }
  };

  const circumference = 2 * Math.PI * 120;
  const gaugeOffset = circumference - (gaugeValue / 200) * circumference;

  const showPhase = (p: string) => {
    if (testMode === "full") return true;
    if (testMode === "ping" && p === "ping") return true;
    if (testMode === "download" && p === "download") return true;
    if (testMode === "upload" && p === "upload") return true;
    return false;
  };

  return (
    <div className="flex flex-col items-center space-y-6 py-4">
      {/* Gauge */}
      <div className="relative w-64 h-64 md:w-80 md:h-80">
        <svg className="w-full h-full -rotate-90" viewBox="0 0 280 280">
          <circle
            cx="140" cy="140" r="120"
            fill="none"
            stroke="currentColor"
            strokeWidth="12"
            className="text-on-surface/5"
          />
          <circle
            cx="140" cy="140" r="120"
            fill="none"
            stroke="currentColor"
            strokeWidth="12"
            strokeDasharray={circumference}
            strokeDashoffset={gaugeOffset}
            strokeLinecap="round"
            className={cn(
              "transition-all duration-500",
              phase === "ping" ? "text-primary" :
              phase === "download" ? "text-success" :
              phase === "upload" ? "text-on-surface-variant" :
              phase === "done" ? getScoreColor(qualityScore) :
              "text-danger"
            )}
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          {phase === "idle" && (
            <>
              <Zap className="w-8 h-8 text-on-surface-variant mb-2" />
              <span className="text-sm text-on-surface-variant">{t("settings.speedTest.ready")}</span>
            </>
          )}
          {(phase === "ping" || phase === "download" || phase === "upload") && (
            <>
              <span className={cn(
                "text-4xl md:text-5xl font-bold",
                phase === "ping" ? "text-primary" :
                phase === "download" ? "text-success" : "text-on-surface-variant"
              )}>
                {gaugeValue}
              </span>
              <span className="text-sm text-on-surface-variant mt-1">
                {phase === "ping" ? "ms" : "Mbps"}
              </span>
              <span className="text-xs text-on-surface-variant/60 mt-1 uppercase tracking-wider">
                {gaugeLabel}
              </span>
            </>
          )}
          {phase === "done" && (
            <>
              <span className={cn("text-4xl md:text-5xl font-bold", getScoreColor(qualityScore))}>
                {qualityScore}
              </span>
              <span className="text-sm text-on-surface-variant mt-1">/ 100</span>
              <span className={cn("text-sm font-medium mt-1", getScoreColor(qualityScore))}>
                {qualityLabel}
              </span>
            </>
          )}
          {phase === "error" && (
            <>
              <span className="text-2xl font-bold text-danger">{t("settings.speedTest.errorTitle")}</span>
              <span className="text-xs text-on-surface-variant mt-1">{error}</span>
            </>
          )}
        </div>
      </div>

      {/* Phase indicator */}
      <div className="flex items-center gap-3">
        {(["ping", "download", "upload"] as const).map((p) => (
          <div key={p} className={cn("flex items-center gap-2", !showPhase(p) && "opacity-30")}>
            <div className={cn(
              "w-2 h-2 rounded-full",
              phase === p ? "bg-primary animate-pulse" :
              (p === "ping" && (phase === "download" || phase === "upload" || phase === "done")) ? "bg-success" :
              (p === "download" && (phase === "upload" || phase === "done")) ? "bg-on-surface-variant" :
              "bg-on-surface/10"
            )} />
            <span className={cn(
              "text-xs font-medium uppercase tracking-wider",
              phase === p ? "text-primary" :
              (p === "ping" && (phase === "download" || phase === "upload" || phase === "done")) ? "text-success" :
              (p === "download" && (phase === "upload" || phase === "done")) ? "text-on-surface-variant" :
              "text-on-surface-variant/40"
            )}>
              {t(`settings.speedTest.phase.${p}`)}
            </span>
          </div>
        ))}
      </div>

      {/* Results */}
      {(phase === "done" || phase === "error") && (
        <div className="grid grid-cols-3 gap-4 w-full max-w-lg">
          <div className="text-center">
            <p className="text-2xl font-bold text-primary">
              {pingMs !== null ? `${pingMs}` : "—"}
            </p>
            <p className="text-xs text-on-surface-variant">{t("settings.speedTest.msPing")}</p>
            {jitterMs !== null && (
              <p className="text-[10px] text-on-surface-variant/60">{t("settings.speedTest.jitter", { value: jitterMs })}</p>
            )}
          </div>
          <div className="text-center">
            <p className="text-2xl font-bold text-success">
              {finalDl > 0 ? `${finalDl}` : "—"}
            </p>
            <p className="text-xs text-on-surface-variant">{t("settings.speedTest.mbpsDown")}</p>
          </div>
          <div className="text-center">
            <p className="text-2xl font-bold text-on-surface-variant">
              {finalUl > 0 ? `${finalUl}` : "—"}
            </p>
            <p className="text-xs text-on-surface-variant">{t("settings.speedTest.mbpsUp")}</p>
          </div>
        </div>
      )}

      {/* Test mode selector + Run button */}
      <div className="flex items-center gap-3">
        <div className="flex gap-1 bg-surface-1 rounded-lg p-1">
          {([
            { value: "full" as TestMode, label: t("settings.speedTest.modeFull") },
            { value: "ping" as TestMode, label: t("settings.speedTest.phase.ping") },
            { value: "download" as TestMode, label: t("settings.speedTest.phase.download") },
            { value: "upload" as TestMode, label: t("settings.speedTest.phase.upload") },
          ]).map((m) => (
            <button
              key={m.value}
              onClick={() => setTestMode(m.value)}
              disabled={isRunning}
              className={cn(
                "px-3 py-1.5 rounded-md text-xs font-bold uppercase tracking-wider transition-all",
                testMode === m.value
                  ? "bg-primary-container text-on-primary-container"
                  : "text-outline-variant hover:text-on-surface-variant"
              )}
            >
              {m.label}
            </button>
          ))}
        </div>
        <button
          onClick={runTest}
          disabled={isRunning}
          className="px-6 py-2 bg-success text-on-success text-sm font-bold rounded-lg hover:opacity-90 transition-opacity flex items-center gap-2 disabled:opacity-50"
        >
          {isRunning ? (
            <>
              <RefreshCw className="w-4 h-4 animate-spin" />
              {t("settings.speedTest.testing")}
            </>
          ) : (
            <>
              <Zap className="w-4 h-4" />
              {t("settings.speedTest.start")}
            </>
          )}
        </button>
      </div>

      {/* Rerun button */}
      {(phase === "done" || phase === "error") && (
        <button
          onClick={runTest}
          className="px-6 py-2 bg-success text-on-success text-sm font-bold rounded-lg hover:opacity-90 transition-opacity flex items-center gap-2"
        >
          <RefreshCw className="w-4 h-4" />
          {t("settings.speedTest.rerun")}
        </button>
      )}

      {/* API Info */}
      <section className="w-full max-w-lg bg-surface-1 rounded-xl p-4 border border-outline-variant/10">
        <h4 className="text-sm font-bold text-on-surface mb-2 flex items-center gap-1">
          <Gauge className="w-3 h-3 text-primary" />
          {t("settings.speedTest.endpoints")}
        </h4>
        <div className="space-y-1">
          <p className="text-[10px] font-mono text-on-surface-variant">GET  /api/speedtest/ping</p>
          <p className="text-[10px] font-mono text-on-surface-variant">GET  /api/speedtest/download?size=N</p>
          <p className="text-[10px] font-mono text-on-surface-variant">POST /api/speedtest/upload</p>
        </div>
      </section>
    </div>
  );
}

export function DiagnosticsPage() {
  return (
    <div className="pb-16 space-y-6">
      <SpeedTest />
    </div>
  );
}
