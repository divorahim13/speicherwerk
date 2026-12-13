import type { Metadata } from "next";
import "./style.css";

export const metadata: Metadata = {
  title: "SpeicherWerk | Speichervergleich",
  description: "Analyse synthetischer Batteriespeicher-Szenarien",
};
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="de"><body>{children}</body></html>;
}
