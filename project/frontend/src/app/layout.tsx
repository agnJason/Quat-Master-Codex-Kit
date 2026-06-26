import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "./providers";
import { Sidebar } from "@/components/Sidebar";

export const metadata: Metadata = {
  title: "Quat Master - Quantitative Strategy Dashboard",
  description: "A-Stock quantitative trading strategy dashboard",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN" className="h-full antialiased dark">
      <body className="min-h-full flex bg-gray-950 text-gray-100">
        <Providers>
          <Sidebar />
          <main className="flex-1 ml-60 min-h-screen">{children}</main>
        </Providers>
      </body>
    </html>
  );
}
