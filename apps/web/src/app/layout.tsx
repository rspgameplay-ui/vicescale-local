import type { Metadata } from "next";
import { Anton, Montserrat } from "next/font/google";
import "./globals.css";
import { Sidebar } from "@/components/dashboard/sidebar";
import { Toaster } from "sonner";

// Mesmas fontes que o worker queima nas legendas, para o preview dos templates bater com o render.
const montserrat = Montserrat({ subsets: ["latin"], weight: ["400", "800"], variable: "--font-montserrat" });
const anton = Anton({ subsets: ["latin"], weight: "400", variable: "--font-anton" });

export const metadata: Metadata = {
  title: "ViceScale Local — Studio",
  description: "Plataforma local 100% open-source de automação de vídeos virais",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="pt-BR" className={`dark ${montserrat.variable} ${anton.variable}`}>
      {/* Extensões (ex: Bitdefender) injetam atributos no body antes da hidratação. */}
      <body className="bg-background text-foreground antialiased" suppressHydrationWarning>
        <div className="flex min-h-screen flex-col bg-pink-glow lg:flex-row">
          <Sidebar />
          <main className="min-w-0 flex-1 lg:overflow-y-auto">{children}</main>
        </div>
        <Toaster theme="dark" position="top-right" richColors />
      </body>
    </html>
  );
}
