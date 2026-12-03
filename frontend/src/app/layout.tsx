import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "TriageSwarm L2 — Multi-Agent Engineering Triage & Hybrid RAG",
  description:
    "L2 Technical Support-to-Engineering Triage Swarm powered by LangGraph, Hybrid RAG (Qdrant + BM25 + RRF), Adversarial Critic Verification, and Groq Tiered Inference.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <head>
        <meta name="color-scheme" content="light dark" />
      </head>
      <body>{children}</body>
    </html>
  );
}
