import type { Metadata } from "next";
import { Fraunces, Outfit } from "next/font/google";
import { SessionProvider } from "@/components/SessionProvider";
import { isGcp, readSession } from "@/lib/session";
import "katex/dist/katex.min.css";
import "./globals.css";

const sans = Outfit({
  subsets: ["latin"],
  variable: "--font-sans",
});

const display = Fraunces({
  subsets: ["latin"],
  variable: "--font-display",
});

export const metadata: Metadata = {
  title: "PaperLoom",
  description: "A research paper reader with a page-citing ReAct assistant, for a local desk or the hosted site.",
};

export const dynamic = "force-dynamic";

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const storage = isGcp() ? "gcp" : "local";
  const user = storage === "gcp" ? await readSession() : null;
  return (
    <html lang="en">
      <body className={`${sans.variable} ${display.variable} font-sans antialiased`}>
        <SessionProvider initial={{ storage, user }}>{children}</SessionProvider>
      </body>
    </html>
  );
}
