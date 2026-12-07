"""
prototipo.py -- PROTOTIPO CON DATI INVENTATI, non legge ancora il GitHub Project.

Modello adottato dal gruppo: sulle issue si registrano SOLO le ore effettive
(con il ruolo in cui sono state svolte). Il preventivo di riferimento è quello
della candidatura (Preventivo costi e impegni): 570 ore divise per ruolo e
95 ore per ciascun membro, senza ripartizione individuale per ruolo.

Per uno sprint genera il file sprint_N_consuntivo.tex con:
  1. attività svolte nello sprint (issue, membro, ruolo, ore effettive);
  2. ore e costi dello sprint per membro e ruolo;
  3. avanzamento rispetto al preventivo, per ruolo (ore consumate, residue,
     percentuale consumata) e tendenza (proiezione a fine progetto);
  4. ore svolte da ogni membro per ruolo e residue sulle sue 95;
  5. Burndown di progetto: ore residue dopo ogni sprint, linea ideale e
     proiezione (dati nel file sprint_N_burndown.csv, richiede pgfplots).

Manca la lettura dei dati dal Project (query GraphQL tramite `gh`) e dal file
pianificazione.toml: qui i dati sono le costanti in fondo alla sezione DATI.

Uso, dalla radice del repository:
    python .github/scripts/ore/prototipo.py [cartella_di_uscita]
Senza argomenti scrive in ./esempio_ore/ (cartella da non committare).
"""
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("esempio_ore")
OUT.mkdir(parents=True, exist_ok=True)
# Percorso del CSV del Burndown visto dal documento che compila (nel Piano di
# Progetto i file generati stanno in chapter/generati/)
PERCORSO_CSV = "chapter/generati"

# ============================== DATI ==============================
# Nello script definitivo: ruoli e membri da pianificazione.toml,
# date degli sprint dal campo Sprint del Project, attività dalle issue.
RUOLI = [  # nome, sigla, tariffa, ore totali (Preventivo della candidatura)
    ("Responsabile", "Re", 30, 54), ("Amministratore", "Am", 20, 42),
    ("Analista", "An", 25, 78), ("Progettista", "Pg", 25, 96),
    ("Programmatore", "Pr", 15, 162), ("Verificatore", "Ve", 15, 138),
]
MEMBRI = ["Membro A", "Membro B", "Membro C", "Membro D", "Membro E", "Membro F"]
INIZIO_PROGETTO = date(2026, 11, 4)
FINE_SPRINT = {1: date(2026, 11, 15), 2: date(2026, 11, 29), 3: date(2026, 12, 13),
               4: date(2026, 12, 27), 5: date(2027, 1, 10), 6: date(2027, 1, 24),
               7: date(2027, 2, 7), 8: date(2027, 2, 21), 9: date(2027, 3, 7),
               10: date(2027, 3, 19)}
SPRINT = 4  # sprint di cui generare le tabelle

# Issue con ore effettive (inventate): sprint, titolo, membro, ruolo, ore
ISSUE = [
    (1, "Norme di Progetto: prima stesura", "Membro A", "Amministratore", 6),
    (1, "Glossario: prima stesura", "Membro B", "Amministratore", 4),
    (1, "Verifica Norme di Progetto", "Membro C", "Verificatore", 2),
    (1, "Riunioni Sprint 1", "Membro D", "Responsabile", 3),
    (1, "Analisi dei Requisiti: casi d'uso", "Membro E", "Analista", 6),
    (1, "Analisi dei Requisiti: attori", "Membro F", "Analista", 5),
    (2, "Analisi dei Requisiti: requisiti funzionali", "Membro A", "Analista", 7),
    (2, "Analisi dei Requisiti: tracciamento", "Membro B", "Analista", 6),
    (2, "Verifica Analisi dei Requisiti", "Membro C", "Verificatore", 4),
    (2, "Riunioni Sprint 2", "Membro E", "Responsabile", 3),
    (2, "Setup GitHub Project", "Membro F", "Amministratore", 3),
    (2, "Piano di Progetto: struttura", "Membro D", "Responsabile", 3),
    (3, "Piano di Progetto: pianificazione", "Membro A", "Responsabile", 5),
    (3, "Piano di Progetto: analisi dei rischi", "Membro B", "Responsabile", 4),
    (3, "Piano di Qualifica: metriche", "Membro C", "Amministratore", 5),
    (3, "Verifica Piano di Progetto", "Membro D", "Verificatore", 3),
    (3, "Scheletro del Proof of Concept", "Membro E", "Programmatore", 6),
    (3, "Verifica Piano di Qualifica", "Membro F", "Verificatore", 2),
    (4, "Analisi dei Requisiti: aggiornamento", "Membro B", "Analista", 5),
    (4, "Piano di Qualifica: strategie di verifica", "Membro C", "Amministratore", 4),
    (4, "Proof of Concept: estrazione con LLM", "Membro C", "Programmatore", 7.5),
    (4, "Proof of Concept: architettura", "Membro D", "Progettista", 3),
    (4, "Proof of Concept: lettura delle e-mail", "Membro E", "Programmatore", 4.5),
    (4, "Verifica Proof of Concept", "Membro E", "Verificatore", 2.5),
    (4, "Verifica Analisi dei Requisiti", "Membro A", "Verificatore", 1.5),
    (4, "Riunioni Sprint 4", "Membro A", "Responsabile", 3.5),
    (4, "Verifica Piano di Qualifica", "Membro F", "Verificatore", 2),
]
# ==================================================================

SIGLA = {r: s for r, s, _, _ in RUOLI}
TARIFFA = {r: t for r, _, t, _ in RUOLI}
TOTALE_RUOLO = {r: o for r, _, _, o in RUOLI}
ORE_MEMBRO = 95  # impegno individuale del Preventivo
LEGENDA = ("Re = Responsabile, Am = Amministratore, An = Analista, "
           "Pg = Progettista, Pr = Programmatore, Ve = Verificatore")


def num(x):
    s = f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def euro(x):
    return num(x) + " \\texteuro"


def perc(x):
    return num(100 * x) + "\\%"


def grassetto(x):
    return f"\\textbf{{{x}}}"


def tex(s):
    for a, b in (("\\", "\\textbackslash{}"), ("&", "\\&"), ("%", "\\%"), ("$", "\\$"),
                 ("#", "\\#"), ("_", "\\_"), ("{", "\\{"), ("}", "\\}")):
        s = s.replace(a, b)
    return s


def tabella(colonne, intestazione, righe, didascalia, etichetta, legenda=""):
    t = ["\\begin{center}", "\t\\renewcommand{\\arraystretch}{1.3}", "\t\\small",
         f"\t\\begin{{tabular}}{{{colonne}}}", "\t\t\\hline", "\t\t\\rowcolor[gray]{0.88}",
         "\t\t" + " & ".join(grassetto(h) for h in intestazione) + " \\\\", "\t\t\\hline"]
    t += ["\t\t" + " & ".join(r) + " \\\\ \\hline" for r in righe]
    t += ["\t\\end{tabular}"]
    if legenda:
        t += [f"\t\\\\[2pt]{{\\footnotesize {legenda}}}"]
    t += [f"\t\\captionof{{table}}{{{didascalia}}}", f"\t\\label{{{etichetta}}}", "\\end{center}"]
    return "\n".join(t)


N = SPRINT
ordine_ruolo = {r: i for i, (r, *_) in enumerate(RUOLI)}
sprint_issue = [i for i in ISSUE if i[0] == N]

# ore per (sprint, membro, ruolo)
ore = defaultdict(float)
for s, _, m, r, h in ISSUE:
    ore[(s, m, r)] += h


def cumulate(fino_a, m=None, r=None):
    return sum(h for (s, mm, rr), h in ore.items()
               if s <= fino_a and (m is None or mm == m) and (r is None or rr == r))


parti = ["% FILE GENERATO DALLO SCRIPT DELLE ORE: non modificare a mano."]

# 1. Attività svolte
righe = [[tex(t), m, SIGLA[r], num(h)]
         for _, t, m, r, h in sorted(sprint_issue, key=lambda i: (MEMBRI.index(i[2]), ordine_ruolo[i[3]]))]
righe.append([grassetto("Totale"), "", "", grassetto(num(sum(i[4] for i in sprint_issue)))])
parti += ["\\subparagraph{Attività svolte}",
          tabella("|p{7cm}|l|c|r|", ["Attività", "Membro", "Ruolo", "Ore"], righe,
                  f"Attività svolte nello Sprint {N}", f"tab:sprint_{N}_attivita", LEGENDA)]

# 2. Ore e costi dello sprint per membro e ruolo
righe = []
tot_ruolo = defaultdict(float)
for m in MEMBRI:
    riga, tot = [m], 0
    for r, *_ in RUOLI:
        h = ore[(N, m, r)]
        riga.append(num(h) if h else "--"); tot += h; tot_ruolo[r] += h
    riga.append(grassetto(num(tot))); righe.append(riga)
righe.append([grassetto("Ore")] + [grassetto(num(tot_ruolo[r])) for r, *_ in RUOLI]
             + [grassetto(num(sum(tot_ruolo.values())))])
costo_sprint = sum(tot_ruolo[r] * TARIFFA[r] for r in tot_ruolo)
righe.append([grassetto("Costo")] + [euro(tot_ruolo[r] * TARIFFA[r]) for r, *_ in RUOLI]
             + [grassetto(euro(costo_sprint))])
parti += ["\\subparagraph{Ore dello sprint}",
          tabella("|l|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Totale"], righe,
                  f"Ore e costi per membro e ruolo nello Sprint {N}", f"tab:sprint_{N}_ore", LEGENDA)]

# 3. Avanzamento rispetto al preventivo, per ruolo
righe = []
for r, s, t, o in RUOLI:
    usate = cumulate(N, r=r)
    righe.append([r, num(o), num(usate), num(o - usate), perc(usate / o), euro((o - usate) * t)])
tot_prev = sum(TOTALE_RUOLO.values()); tot_usate = cumulate(N)
costo_prev = sum(o * t for _, _, t, o in RUOLI)
costo_usato = sum(cumulate(N, r=r) * TARIFFA[r] for r, *_ in RUOLI)
righe.append([grassetto("Totale"), grassetto(num(tot_prev)), grassetto(num(tot_usate)),
              grassetto(num(tot_prev - tot_usate)), grassetto(perc(tot_usate / tot_prev)),
              grassetto(euro(costo_prev - costo_usato))])
parti += ["\\subparagraph{Avanzamento rispetto al preventivo}",
          tabella("|l|r|r|r|r|r|", ["Ruolo", "Ore prev.", "Ore consumate", "Ore residue",
                                    "\\% consumata", "Costo residuo"], righe,
                  f"Avanzamento per ruolo al termine dello Sprint {N}", f"tab:sprint_{N}_avanzamento")]

# Tendenza: confronto tra tempo trascorso e ore consumate, proiezione lineare
giorni_tot = (FINE_SPRINT[10] - INIZIO_PROGETTO).days + 1
giorni = (FINE_SPRINT[N] - INIZIO_PROGETTO).days + 1
quota_tempo = giorni / giorni_tot
quota_ore = tot_usate / tot_prev
proiezione = tot_usate / quota_tempo
parti += [
    f"Al termine dello Sprint {N} è trascorso il {perc(quota_tempo)} della durata del progetto "
    f"e sono state consumate {num(tot_usate)} ore, pari al {perc(quota_ore)} del preventivo. "
    f"Mantenendo il ritmo attuale, al termine del progetto il gruppo avrebbe svolto circa "
    f"{num(proiezione)} ore sulle {num(tot_prev)} preventivate"
    + (", con un ritardo da recuperare negli sprint successivi." if proiezione < tot_prev
       else ", con il rischio di superare il preventivo.")]

# 4. Ore svolte da ciascun membro dall'inizio del progetto e residuo sulle 95 ore
# (il Preventivo impegna ogni membro a 95 ore, senza fissarne la ripartizione per ruolo)
righe = []; col = defaultdict(float)
for m in MEMBRI:
    riga, tot = [m], 0
    for r, *_ in RUOLI:
        h = cumulate(N, m, r)
        riga.append(num(h) if h else "--"); tot += h; col[r] += h
    riga += [grassetto(num(tot)), num(ORE_MEMBRO - tot)]; righe.append(riga)
tot_tutti = sum(col.values())
righe.append([grassetto("Totale")] + [grassetto(num(col[r])) for r, *_ in RUOLI]
             + [grassetto(num(tot_tutti)), grassetto(num(ORE_MEMBRO * len(MEMBRI) - tot_tutti))])
parti += ["\\subparagraph{Ore per membro}",
          tabella("|l|r|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Svolte", "Residue"],
                  righe, f"Ore svolte per membro e ruolo dall'inizio del progetto e ore residue "
                  f"sulle {ORE_MEMBRO} individuali, al termine dello Sprint {N}",
                  f"tab:sprint_{N}_ore_membro", LEGENDA)]

# 5. Burndown di progetto
csv = ["sprint,residue,ideale,proiezione"]
media = tot_usate / N
for s in range(0, 11):
    g = 0 if s == 0 else (FINE_SPRINT[s] - INIZIO_PROGETTO).days + 1
    ideale = tot_prev * (1 - g / giorni_tot)
    residue = f"{tot_prev - cumulate(s):.2f}" if s <= N else "nan"
    proj = f"{tot_prev - media * s:.2f}" if s >= N else "nan"
    csv.append(f"{s},{residue},{ideale:.2f},{proj}")
(OUT / f"sprint_{N}_burndown.csv").write_text("\n".join(csv) + "\n", encoding="utf-8")
f = f"{PERCORSO_CSV}/sprint_{N}_burndown.csv"
parti += ["\\subparagraph{Burndown}",
          "\\begin{center}\n\\begin{tikzpicture}\n"
          "\\begin{axis}[width=0.9\\textwidth, height=6.5cm, xlabel={Sprint}, ylabel={Ore residue},"
          " xmin=0, xmax=10, ymin=0, xtick={0,...,10}, grid=major, legend pos=north east,"
          " unbounded coords=jump]\n"
          f"\\addplot[thick, blue, mark=*] table[x=sprint, y=residue, col sep=comma] {{{f}}};\n"
          f"\\addplot[dashed, gray] table[x=sprint, y=ideale, col sep=comma] {{{f}}};\n"
          f"\\addplot[dotted, thick, orange] table[x=sprint, y=proiezione, col sep=comma] {{{f}}};\n"
          "\\legend{Effettivo, Ideale, Proiezione}\n\\end{axis}\n\\end{tikzpicture}\n"
          f"\\captionof{{figure}}{{Ore residue del progetto al termine dello Sprint {N}}}\n"
          f"\\label{{fig:sprint_{N}_burndown}}\n\\end{{center}}"]

(OUT / f"sprint_{N}_consuntivo.tex").write_text("\n\n".join(parti) + "\n", encoding="utf-8")
print(f"Sprint {N}: {sum(i[4] for i in sprint_issue)} ore nello sprint, "
      f"{tot_usate} consumate in tutto, proiezione {proiezione:.1f}")
