import type { Metadata } from "next";
import { Fraunces, Outfit } from "next/font/google";
import { SessionProvider } from "@/components/SessionProvider";
import { isGcp, readSession } from "@/lib/session";
import { publicSiteUrl } from "@/lib/site-url";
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

const siteUrl = publicSiteUrl();
const previewTitle = "PaperLoom";
const previewDescription = "Your research assistant";
const previewImage = {
  url: `${siteUrl}/opengraph-image`,
  width: 1200,
  height: 630,
  alt: "PaperLoom — Your research assistant",
  type: "image/png",
};

export const metadata: Metadata = {
  metadataBase: new URL(siteUrl),
  title: "PaperLoom",
  description: "A research paper reader with a page-citing ReAct assistant, for a local desk or the hosted site.",
  openGraph: {
    title: previewTitle,
    description: previewDescription,
    url: siteUrl,
    siteName: "PaperLoom",
    type: "website",
    images: [previewImage],
  },
  twitter: {
    card: "summary_large_image",
    title: previewTitle,
    description: previewDescription,
    images: [previewImage.url],
  },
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
