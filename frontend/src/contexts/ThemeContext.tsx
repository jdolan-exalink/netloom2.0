import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { applyTheme, resolveInitialTheme, type ThemeId } from "@/lib/theme";

interface ThemeContextValue {
  theme: ThemeId;
  setTheme: (id: ThemeId) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<ThemeId>(resolveInitialTheme);

  useEffect(() => {
    // Apply only: the default must not be stored as if the user had chosen it.
    applyTheme(theme, false);
  }, [theme]);

  const setTheme = useCallback((id: ThemeId) => {
    applyTheme(id, true); // an explicit choice is remembered
    setThemeState(id);
  }, []);

  return <ThemeContext.Provider value={{ theme, setTheme }}>{children}</ThemeContext.Provider>;
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used within ThemeProvider");
  return ctx;
}
