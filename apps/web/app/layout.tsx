import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono, Noto_Sans_SC } from "next/font/google";
import { ToastProvider } from "@/components/ui";
import "./globals.css";

const geist = Geist({ subsets: ["latin"], variable: "--font-geist", display: "swap" });
const geistMono = Geist_Mono({ subsets: ["latin"], variable: "--font-geist-mono", display: "swap", preload: false });
// Chinese fallback after the platform fonts (PingFang SC / Hiragino / YaHei), see --font-sans in globals.css.
const notoSC = Noto_Sans_SC({ weight: ["400", "500", "600"], variable: "--font-noto-sc", display: "swap", preload: false });

export const metadata: Metadata = {
  title: { default: "Kiro", template: "%s · Kiro" },
  description: "Kiro — messaging, calls and a caring companion between patients and their nurses.",
  applicationName: "Kiro",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#fbfbfa",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${geist.variable} ${geistMono.variable} ${notoSC.variable}`}>
      <body className="min-h-dvh">
        <ToastProvider>{children}</ToastProvider>
      </body>
    </html>
  );
}
