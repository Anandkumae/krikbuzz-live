"use client";

import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ApiError, authApi } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

export default function SignupPage() {
  const router = useRouter();
  const setUser = useAuthStore((state) => state.setUser);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const signupMutation = useMutation({
    mutationFn: () =>
      authApi.signup({
        name: name.trim(),
        email: email.trim(),
        password,
      }),
    onSuccess: (data) => {
      setUser(data.user);
      router.push("/matches/demo");
    },
    onError: (error: unknown) => {
      setErrorMessage(
        error instanceof ApiError
          ? error.detail
          : "Unable to create account right now. Please try again.",
      );
    },
  });

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMessage(null);
    if (!name.trim()) {
      setErrorMessage("Enter your display name.");
      return;
    }
    if (!email.trim() || !email.includes("@")) {
      setErrorMessage("Enter a valid email address.");
      return;
    }
    if (password.length < 8) {
      setErrorMessage("Password must be at least 8 characters.");
      return;
    }
    signupMutation.mutate();
  };

  return (
    <main className="mx-auto flex min-h-[calc(100vh-8rem)] max-w-sm flex-col justify-center px-4 py-10">
      <div className="rounded-md border border-line bg-surface p-6">
        <h1 className="text-lg font-bold tracking-tight text-fg">
          Create a fan account
        </h1>
        <p className="mt-1 text-xs text-fg-secondary">
          Join live over predictions, leaderboards, and match chat.
        </p>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4" noValidate>
          <div>
            <label
              htmlFor="signup-name"
              className="block text-xs font-medium text-fg-secondary"
            >
              Display name
            </label>
            <input
              id="signup-name"
              name="name"
              type="text"
              autoComplete="name"
              required
              maxLength={120}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Aarav Sharma"
              className="mt-1 w-full rounded border border-line-strong bg-surface px-3 py-2 text-sm text-fg placeholder:text-fg-muted focus:border-accent"
            />
          </div>

          <div>
            <label
              htmlFor="signup-email"
              className="block text-xs font-medium text-fg-secondary"
            >
              Email
            </label>
            <input
              id="signup-email"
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
              htmlFor="signup-password"
              className="block text-xs font-medium text-fg-secondary"
            >
              Password
            </label>
            <input
              id="signup-password"
              name="password"
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Minimum 8 characters"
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
            disabled={signupMutation.isPending}
            className="w-full rounded bg-accent px-4 py-2 text-sm font-semibold text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
          >
            {signupMutation.isPending ? "Creating account…" : "Sign up"}
          </button>
        </form>

        <p className="mt-5 border-t border-line pt-4 text-center text-xs text-fg-secondary">
          Already have an account?{" "}
          <Link href="/login" className="font-semibold text-accent hover:underline">
            Log in
          </Link>
        </p>
      </div>
    </main>
  );
}
