import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import { initI18n } from "@/i18n";

initI18n();

// Vitest runs without globals, so Testing Library cannot register its own cleanup.
afterEach(() => cleanup());
