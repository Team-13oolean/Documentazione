"""
prototipo.py -- PROTOTIPO CON DATI INVENTATI, non legge ancora il GitHub Project.

Genera le tabelle LaTeX di uno sprint di esempio (preventivo, consuntivo,
ore residue per ruolo e per membro e ruolo, Burndown), nello stesso formato
che dovrà produrre lo script definitivo. Serve come punto di partenza:
  - i calcoli (Δ ore e costi, residui) e la formattazione dei numeri
    all'italiana sono già quelli previsti;
  - manca la lettura dei dati dal Project (query GraphQL tramite `gh`) e del
    file di configurazione: qui i dati sono le costanti ISSUE e PRECEDENTI.

Uso, dalla radice del repository:
    python .github/scripts/ore/prototipo.py [cartella_di_uscita]
Senza argomenti scrive in ./esempio_ore/ (cartella da non committare).
Il Burndown richiede \\usepackage{pgfplots} nel documento che include i file.
"""
import sys
from collections import defaultdict
from pathlib import Path

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("esempio_ore")
OUT.mkdir(parents=True, exist_ok=True)
# Percorso del CSV del Burndown visto dal documento che compila (nel Piano di
# Progetto i file generati stanno in chapter/generati/)
PERCORSO_CSV = "chapter/generati"

N = 4
DURATA = 14  # giorni
RUOLI = [  # chiave, sigla, tariffa, ore totali (Preventivo)
    ("Responsabile", "Re", 30, 54), ("Amministratore", "Am", 20, 42),
    ("Analista", "An", 25, 78), ("Progettista", "Pg", 25, 96),
    ("Programmatore", "Pr", 15, 162), ("Verificatore", "Ve", 15, 138),
]
SIGLA = {r: s for r, s, _, _ in RUOLI}
TARIFFA = {r: t for r, _, t, _ in RUOLI}
MEMBRI = ["Membro A", "Membro B", "Membro C", "Membro D", "Membro E", "Membro F"]
BUDGET = {r: o / len(MEMBRI) for r, _, _, o in RUOLI}  # 9, 7, 13, 16, 27, 23

# Issue dello sprint (dati inventati): membro, ruolo, ore stimate, ore effettive, giorno di chiusura
ISSUE = [
    ("Membro A", "Responsabile",   3.0, 3.5, 14),
    ("Membro A", "Verificatore",   2.0, 1.5, 9),
    ("Membro B", "Analista",       4.0, 5.0, 8),
    ("Membro B", "Amministratore", 1.5, 1.5, 3),
    ("Membro C", "Programmatore",  6.0, 7.5, 12),
    ("Membro C", "Verificatore",   1.5, 1.0, 13),
    ("Membro D", "Progettista",    4.0, 3.0, 10),
    ("Membro D", "Analista",       2.0, 2.0, 6),
    ("Membro E", "Programmatore",  5.0, 4.5, 11),
    ("Membro E", "Verificatore",   2.0, 2.5, 7),
    ("Membro F", "Analista",       3.0, 3.0, 5),
    ("Membro F", "Verificatore",   2.0, 2.0, 14),
]
# Ore già consumate negli sprint precedenti (inventate)
PRECEDENTI = {
    ("Membro A", "Analista"): 6, ("Membro A", "Amministratore"): 3, ("Membro A", "Verificatore"): 4,
    ("Membro B", "Responsabile"): 5, ("Membro B", "Verificatore"): 5, ("Membro B", "Analista"): 3,
    ("Membro C", "Analista"): 7, ("Membro C", "Amministratore"): 4,
    ("Membro D", "Verificatore"): 6, ("Membro D", "Analista"): 5,
    ("Membro E", "Analista"): 6, ("Membro E", "Responsabile"): 3,
    ("Membro F", "Amministratore"): 3, ("Membro F", "Analista"): 5, ("Membro F", "Verificatore"): 3,
}


def num(x):
    s = f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def euro(x):
    return num(x) + " \\texteuro"


def delta(x, valuta=False):
    testo = ("+" if x > 0 else "") + (euro(x) if valuta else num(x))
    if x > 0:
        return f"\\textcolor{{red}}{{({testo})}}"
    if x < 0:
        return f"\\textcolor{{green!50!black}}{{({testo})}}"
    return f"({testo})"


def tabella(colonne, intestazione, righe, didascalia, etichetta, legenda=""):
    t = ["\\begin{center}", "\t\\renewcommand{\\arraystretch}{1.3}", "\t\\small",
         f"\t\\begin{{tabular}}{{{colonne}}}", "\t\t\\hline", "\t\t\\rowcolor[gray]{0.88}",
         "\t\t" + " & ".join(f"\\textbf{{{h}}}" for h in intestazione) + " \\\\", "\t\t\\hline"]
    t += ["\t\t" + " & ".join(r) + " \\\\ \\hline" for r in righe]
    t += ["\t\\end{tabular}"]
    if legenda:
        t += [f"\t\\\\[2pt]{{\\footnotesize {legenda}}}"]
    t += [f"\t\\captionof{{table}}{{{didascalia}}}", f"\t\\label{{{etichetta}}}", "\\end{center}"]
    return "\n".join(t)


ordine_ruolo = {r: i for i, (r, *_ ) in enumerate(RUOLI)}
prev, eff = defaultdict(float), defaultdict(float)
for m, r, s, e, _ in ISSUE:
    prev[(m, r)] += s
    eff[(m, r)] += e
coppie = sorted(prev, key=lambda k: (MEMBRI.index(k[0]), ordine_ruolo[k[1]]))

# ---------------- Preventivo
righe, tot_o, tot_c = [], 0, 0
for m, r in coppie:
    o = prev[(m, r)]; c = o * TARIFFA[r]
    righe.append([m, SIGLA[r], num(o), euro(c)]); tot_o += o; tot_c += c
righe.append(["\\textbf{Totale}", "", f"\\textbf{{{num(tot_o)}}}", f"\\textbf{{{euro(tot_c)}}}"])
LEG = "Re = Responsabile, Am = Amministratore, An = Analista, Pg = Progettista, Pr = Programmatore, Ve = Verificatore"
preventivo = ("% FILE GENERATO: non modificare a mano.\n\\subparagraph{Preventivo}\n"
              + tabella("|l|c|r|r|", ["Membro", "Ruolo", "Ore prev.", "Costo prev."], righe,
                        f"Preventivo dello Sprint {N}", f"tab:sprint_{N}_preventivo", LEG) + "\n")
(OUT / f"sprint_{N}_preventivo.tex").write_text(preventivo, encoding="utf-8")

# ---------------- Consuntivo
righe = []; T = defaultdict(float)
for m, r in coppie:
    o_p, o_e = prev[(m, r)], eff[(m, r)]
    c_e = o_e * TARIFFA[r]; d_o = o_e - o_p; d_c = d_o * TARIFFA[r]
    righe.append([m, SIGLA[r], num(o_p), num(o_e), delta(d_o), euro(c_e), delta(d_c, True)])
    T["p"] += o_p; T["e"] += o_e; T["c"] += c_e; T["dc"] += d_c
righe.append(["\\textbf{Totale}", "", f"\\textbf{{{num(T['p'])}}}", f"\\textbf{{{num(T['e'])}}}",
              delta(T["e"] - T["p"]), f"\\textbf{{{euro(T['c'])}}}", delta(T["dc"], True)])
consuntivo = ["% FILE GENERATO: non modificare a mano.", "\\subparagraph{Consuntivo}",
              tabella("|l|c|r|r|r|r|r|", ["Membro", "Ruolo", "Ore prev.", "Ore eff.", "$\\Delta$ ore",
                                          "Costo eff.", "$\\Delta$ costo"], righe,
                      f"Consuntivo dello Sprint {N}", f"tab:sprint_{N}_consuntivo")]

# ---------------- Residui
usate = defaultdict(float)
for k, v in PRECEDENTI.items():
    usate[k] += v
for k, v in eff.items():
    usate[k] += v
righe = []; tr = tc = 0
for r, s, t, o in RUOLI:
    res = o - sum(usate[(m, r)] for m in MEMBRI)
    righe.append([r, num(res), f"{t} \\texteuro", euro(res * t)]); tr += res; tc += res * t
righe.append(["\\textbf{Totale}", f"\\textbf{{{num(tr)}}}", "", f"\\textbf{{{euro(tc)}}}"])
consuntivo += ["\\subparagraph{Ore residue per ruolo}",
               tabella("|l|r|r|r|", ["Ruolo", "Ore residue", "Costo orario", "Costo residuo"], righe,
                       f"Ore residue per ruolo al termine dello Sprint {N}", f"tab:sprint_{N}_residuo_ruolo")]

righe = []; col_tot = defaultdict(float)
for m in MEMBRI:
    riga = [m]; tot = 0
    for r, *_ in RUOLI:
        res = BUDGET[r] - usate[(m, r)]
        riga.append(num(res)); tot += res; col_tot[r] += res
    riga.append(f"\\textbf{{{num(tot)}}}"); righe.append(riga)
righe.append(["\\textbf{Totale}"] + [f"\\textbf{{{num(col_tot[r])}}}" for r, *_ in RUOLI]
             + [f"\\textbf{{{num(sum(col_tot.values()))}}}"])
consuntivo += ["\\subparagraph{Ore residue per membro e ruolo}",
               tabella("|l|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Totale"], righe,
                       f"Ore residue per membro e ruolo al termine dello Sprint {N}",
                       f"tab:sprint_{N}_residuo_membro", LEG)]

# ---------------- Burndown
totale = sum(i[2] for i in ISSUE)
righe_csv = ["giorno,rimanenti,ideale"]
for g in range(0, DURATA + 1):
    chiuse = sum(i[2] for i in ISSUE if i[4] <= g)
    righe_csv.append(f"{g},{totale - chiuse:.2f},{totale * (1 - g / DURATA):.2f}")
(OUT / f"sprint_{N}_burndown.csv").write_text("\n".join(righe_csv) + "\n", encoding="utf-8")
consuntivo += ["\\subparagraph{Burndown}",
               "\\begin{center}\n\\begin{tikzpicture}\n\\begin{axis}[width=0.9\\textwidth, height=6.5cm,"
               " xlabel={Giorno dello sprint}, ylabel={Ore stimate rimanenti}, xmin=0, xmax=" + str(DURATA) + ","
               " ymin=0, grid=major, legend pos=north east]\n"
               f"\\addplot[thick, blue, mark=*, mark size=1.5pt] table[x=giorno, y=rimanenti, col sep=comma] {{{PERCORSO_CSV}/sprint_{N}_burndown.csv}};\n"
               f"\\addplot[dashed, gray] table[x=giorno, y=ideale, col sep=comma] {{{PERCORSO_CSV}/sprint_{N}_burndown.csv}};\n"
               "\\legend{Effettivo, Ideale}\n\\end{axis}\n\\end{tikzpicture}\n"
               f"\\captionof{{figure}}{{Burndown dello Sprint {N}}}\n\\label{{fig:sprint_{N}_burndown}}\n\\end{{center}}"]
(OUT / f"sprint_{N}_consuntivo.tex").write_text("\n\n".join(consuntivo) + "\n", encoding="utf-8")
print("preventivo", tot_o, "effettive", T["e"], "residuo totale", tr)
