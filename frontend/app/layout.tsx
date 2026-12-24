import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import { AppHeader } from "@/components/AppHeader";
import { ServiceWorkerRegistrar } from "@/components/ServiceWorkerRegistrar";
import "./globals.css";
import { Providers } from "./providers";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Krikbuzz Live — Cricket Match Centre",
  description:
    "Live ball-by-ball cricket scores, commentary, over predictions, leaderboard, fan chat, and grounded Ask the Match Q&A.",
  manifest: "/manifest.webmanifest",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#0c0e11" },
  ],
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={inter.variable} suppressHydrationWarning>
      <body className="min-h-screen bg-canvas font-sans text-fg antialiased">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:bg-accent focus:px-3 py-1.5 focus:text-xs focus:font-semibold focus:text-accent-fg"
        >
          Skip to main content
        </a>
        <Providers>
          <ServiceWorkerRegistrar />
          <div className="flex min-h-screen flex-col">
            <AppHeader />
            <div id="main-content" className="flex-1">
              {children}
            </div>
            <footer className="border-t border-line bg-surface py-4 text-center text-xs text-fg-muted">
              Krikbuzz Live · Live cricket scores, commentary &amp; match intelligence
            </footer>
          </div>
        </Providers>
      </body>
    </html>
  );
}
