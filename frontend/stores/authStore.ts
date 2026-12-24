"use client";

import { create } from "zustand";
import type { User } from "@/lib/types";

/**
 * Stores ONLY non-sensitive authenticated user profile metadata in memory.
 * The signed JWT itself is kept strictly in an HttpOnly cookie set by FastAPI,
 * never in localStorage, sessionStorage, or JavaScript-accessible state.
 */
interface AuthState {
  user: User | null;
  hydrated: boolean;
  setUser: (user: User | null) => void;
  markHydrated: () => void;
  clear: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  hydrated: false,
  setUser: (user) => set({ user, hydrated: true }),
  markHydrated: () => set({ hydrated: true }),
  clear: () => set({ user: null, hydrated: true }),
}));
