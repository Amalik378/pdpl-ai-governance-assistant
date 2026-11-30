import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PDPL & AI Governance Assistant",
  description:
    "Ask about Saudi Arabia's Personal Data Protection Law, SDAIA's AI Ethics Principles and the NCA and SAMA cybersecurity frameworks, in English or Arabic. Every answer cites the article it rests on.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
