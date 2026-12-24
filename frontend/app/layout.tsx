import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Krikbuzz Live",
  description: "Real-time cricket match centre",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
