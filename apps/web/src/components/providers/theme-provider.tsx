"use client"

import * as React from "react"

export type Theme = "light" | "dark" | "system"
export type ResolvedTheme = "light" | "dark"

export const THEME_STORAGE_KEY = "huce-kms-theme"

/**
 * Inline script executed in <head> before hydration to apply `.dark` immediately
 * and prevent a flash of the wrong theme (FOUC) on page load/reload.
 */
export const THEME_INIT_SCRIPT = `(function(){try{var k="${THEME_STORAGE_KEY}";var s=localStorage.getItem(k);var m=window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches;var d=s==="dark"||(s==="system"&&m);var r=document.documentElement;if(d){r.classList.add("dark");r.style.colorScheme="dark";}else{r.classList.remove("dark");r.style.colorScheme="light";}}catch(e){}})();`

interface ThemeContextValue {
  theme: Theme
  resolvedTheme: ResolvedTheme
  setTheme: (theme: Theme) => void
  toggleTheme: () => void
}

const ThemeContext = React.createContext<ThemeContextValue | undefined>(undefined)

const listeners = new Set<() => void>()

function emitChange() {
  for (const listener of listeners) {
    listener()
  }
}

function readStoredTheme(fallback: Theme): Theme {
  if (typeof window === "undefined") return fallback
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY)
    if (stored === "light" || stored === "dark" || stored === "system") {
      return stored
    }
  } catch {
    // Ignore storage access errors (e.g. private browsing)
  }
  return fallback
}

function getSystemTheme(): ResolvedTheme {
  if (typeof window === "undefined" || !window.matchMedia) return "light"
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"
}

function subscribeThemeStore(callback: () => void): () => void {
  listeners.add(callback)
  if (typeof window === "undefined") {
    return () => {
      listeners.delete(callback)
    }
  }

  const handleStorage = (event: StorageEvent) => {
    if (event.key === THEME_STORAGE_KEY || event.key === null) {
      callback()
    }
  }
  const media = window.matchMedia?.("(prefers-color-scheme: dark)")
  const handleMedia = () => callback()

  window.addEventListener("storage", handleStorage)
  media?.addEventListener("change", handleMedia)

  return () => {
    listeners.delete(callback)
    window.removeEventListener("storage", handleStorage)
    media?.removeEventListener("change", handleMedia)
  }
}

function applyThemeToDocument(resolved: ResolvedTheme) {
  if (typeof document === "undefined") return
  const root = document.documentElement
  root.classList.toggle("dark", resolved === "dark")
  root.style.colorScheme = resolved
}

export function ThemeProvider({
  children,
  defaultTheme = "light",
}: {
  children: React.ReactNode
  defaultTheme?: Theme
}) {
  const theme = React.useSyncExternalStore<Theme>(
    subscribeThemeStore,
    () => readStoredTheme(defaultTheme),
    () => defaultTheme
  )

  const resolvedTheme = React.useSyncExternalStore<ResolvedTheme>(
    subscribeThemeStore,
    () => {
      const current = readStoredTheme(defaultTheme)
      return current === "system" ? getSystemTheme() : current
    },
    () => (defaultTheme === "dark" ? "dark" : "light")
  )

  React.useEffect(() => {
    applyThemeToDocument(resolvedTheme)
  }, [resolvedTheme])

  const setTheme = React.useCallback((next: Theme) => {
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next)
    } catch {
      // Ignore storage write errors
    }
    const nextResolved: ResolvedTheme = next === "system" ? getSystemTheme() : next
    applyThemeToDocument(nextResolved)
    emitChange()
  }, [])

  const toggleTheme = React.useCallback(() => {
    setTheme(resolvedTheme === "dark" ? "light" : "dark")
  }, [resolvedTheme, setTheme])

  const value = React.useMemo(
    () => ({ theme, resolvedTheme, setTheme, toggleTheme }),
    [theme, resolvedTheme, setTheme, toggleTheme]
  )

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}

export function useTheme(): ThemeContextValue {
  const ctx = React.useContext(ThemeContext)
  if (!ctx) {
    throw new Error("useTheme must be used within a ThemeProvider")
  }
  return ctx
}
