import type { Metadata } from "next";
import { Anek_Devanagari, Anek_Kannada, Anek_Latin } from "next/font/google";
import { Shell } from "@/components/shell";
import "./globals.css";

// One type family drawn for all three call languages.
const latin = Anek_Latin({ variable: "--font-latin", subsets: ["latin"] });
const kannada = Anek_Kannada({ variable: "--font-kannada", subsets: ["kannada"], preload: false });
const devanagari = Anek_Devanagari({ variable: "--font-devanagari", subsets: ["devanagari"], preload: false });

export const metadata: Metadata = { title: "Property tax calls", description: "Calls, promises and follow-ups for ward officers" };

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${latin.variable} ${kannada.variable} ${devanagari.variable}`}>
      <body className="font-sans antialiased"><Shell>{children}</Shell></body>
    </html>
  );
}
