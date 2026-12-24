"use client";

import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ApiError, authApi } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

export default function LoginPage() {
  const router = useRouter();
  const setUser = useAuthStore((state) => state.setUser);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const loginMutation = useMutation({
    mutationFn: () => authApi.login({ email: email.trim(), password }),
    onSuccess: (data) => {
      setUser(data.user);
      router.push("/matches/demo");
    },
    onError: (error: unknown) => {
      setErrorMessage(
        error instanceof ApiError
          ? error.detail
          : "Unable to log in right now. Please try again.",
      );
    },
  });

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMessage(null);
    if (!email.trim() || !password) {
      setErrorMessage("Enter both your email and password.");
      return;
    }
    loginMutation.mutate();
  };

  return (
    <main className="mx-auto flex min-h-[calc(100vh-8rem)] max-w-sm flex-col justify-center px-4 py-10">
      <div className="rounded-md border border-line bg-surface p-6">
        <h1 className="text-lg font-bold tracking-tight text-fg">
          Log in to Krikbuzz Live
        </h1>
        <p className="mt-1 text-xs text-fg-secondary">
          Access predictions, live fan chat, and Ask the Match.
        </p>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4" noValidate>
          <div>
            <label
              htmlFor="login-email"
              className="block text-xs font-medium text-fg-secondary"
            >
              Email
            </label>
            <input
              id="login-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="fan@example.com"
              className="mt-1 w-full rounded border border-line-strong bg-surface px-3 py-2 text-sm text-fg placeholder:text-fg-muted focus:border-accent"
            />
          </div>

          <div>
            <label
              htmlFor="login-password"
              className="block text-xs font-medium text-fg-secondary"
            >
              Password
            </label>
            <input
              id="login-password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              className="mt-1 w-full rounded border border-line-strong bg-surface px-3 py-2 text-sm text-fg placeholder:text-fg-muted focus:border-accent"
            />
          </div>

          {errorMessage && (
            <p
              role="alert"
              className="rounded border border-danger/30 bg-danger-subtle px-3 py-2 text-xs text-danger"
            >
              {errorMessage}
            </p>
          )}

          <button
            type="submit"
            disabled={loginMutation.isPending}
            className="w-full rounded bg-accent px-4 py-2 text-sm font-semibold text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loginMutation.isPending ? "Logging in…" : "Log in"}
          </button>
        </form>

        <p className="mt-5 border-t border-line pt-4 text-center text-xs text-fg-secondary">
          New here?{" "}
          <Link href="/signup" className="font-semibold text-accent hover:underline">
            Create an account
          </Link>
        </p>
      </div>
      <p className="mt-3 text-center text-[11px] text-fg-muted">
        Protected with HttpOnly session cookies. No JWT stored in browser storage.
      </p>
    </main>
  );
}
