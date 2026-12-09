import { describe, expect, it } from "vitest";
import {
  formatDate,
  getFeaturedDocs,
  getLatestDocs,
  isAllowedPath,
  resolveDocPdfPath,
  toDoc,
  type Doc,
} from "@/lib/docs";

describe("docs", () => {
  it("only accepts PDFs under output/", () => {
    expect(toDoc("README.md", 1, "output")).toBeNull();
    expect(toDoc("other/a.pdf", 1, "output")).toBeNull();
  });
  it("derives category and date from the path", () => {
    const d = toDoc(
      "output/Verbali/Verbali interni/verbale_interno_2026-10-15/verbale_interno_2026-10-15.pdf",
      1,
      "output",
    )!;
    expect(d.category).toBe("Verbali / Verbali interni");
    expect(d.date).toBe("2026-10-15");
    expect(d.title).toBe("Verbale interno 2026/10/15");
    expect(formatDate(d.date!)).toBe("2026/10/15");
  });
  it("pdf proxy rejects paths outside output/", () => {
    expect(isAllowedPath("output/../secret.pdf")).toBe(false);
    expect(isAllowedPath("src/a.pdf")).toBe(false);
    expect(isAllowedPath("output/a.pdf")).toBe(true);
  });
  it("resolves document URL paths directly to repo PDF paths", () => {
    const docUrlPath =
      "/documenti/Verbali/Verbali%20interni/verbale_interno_2026-10-26/verbale_interno_2026-10-26.pdf";
    const expectedRepoPath =
      "output/Verbali/Verbali interni/verbale_interno_2026-10-26/verbale_interno_2026-10-26.pdf";

    expect(resolveDocPdfPath(docUrlPath)).toBe(expectedRepoPath);
    expect(resolveDocPdfPath("/documenti/Verbali")).toBeNull();
  });
  it("selects Analisi dei requisiti and Norme di progetto as featured docs", () => {
    const paths = [
      "output/Candidatura/Lettera di Presentazione/lettera_presentazione.pdf",
      "output/Candidatura/Preventivo costi e impegni/preventivo_costi_e_impegni.pdf",
      "output/Candidatura/Valutazione dei capitolati/valutazione_capitolati.pdf",
      "output/Documentazione interna/Glossario/glossario.pdf",
      "output/Documentazione interna/Norme di progetto/norme_di_progetto.pdf",
      "output/RTB/Piano di progetto/piano_di_progetto.pdf",
      "output/RTB/Analisi dei requisiti/analisi_requisiti.pdf",
      "output/Verbali/Verbali interni/verbale_interno_2026-11-27/verbale_interno_2026-11-27.pdf",
    ];
    const docs = paths.map((p) => toDoc(p, 1, "output")).filter((d): d is Doc => d !== null);

    expect(getFeaturedDocs(docs).map((d) => d.rel)).toEqual([
      "RTB/Analisi dei requisiti/analisi_requisiti.pdf",
      "Documentazione interna/Norme di progetto/norme_di_progetto.pdf",
    ]);
  });
  it("selects the 4 latest dated documents ordered by descending date", () => {
    const paths = [
      "output/Documentazione interna/Norme di progetto/norme_di_progetto.pdf",
      "output/RTB/Analisi dei requisiti/analisi_requisiti.pdf",
      "output/Verbali/Verbali interni/verbale_interno_2026-10-26/verbale_interno_2026-10-26.pdf",
      "output/Verbali/Verbali interni/verbale_interno_2026-11-27/verbale_interno_2026-11-27.pdf",
      "output/Verbali/Verbali interni/verbale_interno_2026-10-28/verbale_interno_2026-10-28.pdf",
      "output/Verbali/Verbali interni/verbale_interno_2026-11-04/verbale_interno_2026-11-04.pdf",
      "output/Verbali/Verbali interni/verbale_interno_2026-11-09/verbale_interno_2026-11-09.pdf",
    ];
    const docs = paths.map((p) => toDoc(p, 1, "output")).filter((d): d is Doc => d !== null);

    expect(getLatestDocs(docs).map((d) => d.date)).toEqual([
      "2026-11-27",
      "2026-11-09",
      "2026-11-04",
      "2026-10-28",
    ]);

    const onlyTwoDated = docs.filter((d) => d.date === null || d.date >= "2026-11-09");
    expect(getLatestDocs(onlyTwoDated).map((d) => d.date)).toEqual(["2026-11-27", "2026-11-09"]);
  });
});
