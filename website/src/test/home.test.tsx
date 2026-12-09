import React from "react";
import { describe, expect, it, vi } from "vitest";
import { renderToString } from "react-dom/server";
import { sortDocs, toDoc, type Doc } from "@/lib/docs";

const mockPaths = [
  "output/Candidatura/Lettera di Presentazione/lettera_presentazione.pdf",
  "output/Candidatura/Valutazione dei capitolati/valutazione_capitolati.pdf",
  "output/Documentazione interna/Glossario/glossario.pdf",
  "output/Documentazione interna/Norme di progetto/norme_di_progetto.pdf",
  "output/RTB/Analisi dei requisiti/analisi_requisiti.pdf",
  "output/RTB/Piano di progetto/piano_di_progetto.pdf",
  "output/Verbali/Verbali interni/verbale_interno_2026-11-27/verbale_interno_2026-11-27.pdf",
  "output/Verbali/Verbali interni/verbale_interno_2026-11-09/verbale_interno_2026-11-09.pdf",
  "output/Verbali/Verbali interni/verbale_interno_2026-11-04/verbale_interno_2026-11-04.pdf",
  "output/Verbali/Verbali interni/verbale_interno_2026-10-28/verbale_interno_2026-10-28.pdf",
  "output/Verbali/Verbali interni/verbale_interno_2026-10-26/verbale_interno_2026-10-26.pdf",
];

const mockDocs = sortDocs(
  mockPaths.map((p) => toDoc(p, 1024, "output")).filter((d): d is Doc => d !== null),
);

vi.mock("@/lib/docs.functions", () => ({
  listDocs: vi.fn(async () => ({ docs: mockDocs, error: null })),
}));

vi.mock("next/image", () => ({
  default: ({
    src,
    alt,
    width,
    height,
    className,
  }: {
    src: string;
    alt: string;
    width?: number;
    height?: number;
    className?: string;
  }) => <img src={src} alt={alt} width={width} height={height} className={className} />,
}));

import Index from "@/app/page";

describe("Home page", () => {
  it("renders featured RTB documents and the 4 latest documents by date below", async () => {
    const html = renderToString(await Index());

    const featuredHeadingIndex = html.indexOf("Documenti in evidenza - RTB");
    const latestHeadingIndex = html.indexOf("Ultimi documenti");
    expect(featuredHeadingIndex).toBeGreaterThan(-1);
    expect(latestHeadingIndex).toBeGreaterThan(featuredHeadingIndex);

    const analisiHref = "/documenti/RTB/Analisi%20dei%20requisiti/analisi_requisiti.pdf";
    const normeHref =
      "/documenti/Documentazione%20interna/Norme%20di%20progetto/norme_di_progetto.pdf";
    const analisiIndex = html.indexOf(analisiHref);
    const normeIndex = html.indexOf(normeHref);
    expect(analisiIndex).toBeGreaterThan(featuredHeadingIndex);
    expect(normeIndex).toBeGreaterThan(analisiIndex);
    expect(normeIndex).toBeLessThan(latestHeadingIndex);

    expect(html).not.toContain("lettera_presentazione.pdf");
    expect(html).not.toContain("valutazione_capitolati.pdf");

    const latestOrder = [
      "verbale_interno_2026-11-27.pdf",
      "verbale_interno_2026-11-09.pdf",
      "verbale_interno_2026-11-04.pdf",
      "verbale_interno_2026-10-28.pdf",
    ];
    let prevIndex = latestHeadingIndex;
    for (const file of latestOrder) {
      const idx = html.indexOf(file);
      expect(idx).toBeGreaterThan(prevIndex);
      prevIndex = idx;
    }

    expect(html).not.toContain("verbale_interno_2026-10-26.pdf");
  });
});
