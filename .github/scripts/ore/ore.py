"""
ore.py -- genera il consuntivo di uno sprint del Piano di Progetto leggendo
le ore svolte dal registro delle ore (foglio Google compilato con un modulo)
e i dati fissi da pianificazione.toml.

Modello adottato dal gruppo: ogni riga del registro è un'attività di una
persona in un ruolo (la verifica è una riga a sé, nel ruolo Verificatore), con
i minuti preventivati (colonna "Prev") e quelli svolti (colonna "Minuti").
Ogni riga appartiene allo sprint in cui cade la sua data; le date degli sprint
sono nella scheda "Parametri" dello stesso foglio.
  - Attività pianificata: riga con "Prev".
  - Attività completata: "Minuti" compilato nella stessa riga, oppure in una
    riga successiva senza "Prev" con stessa persona, ruolo e issue (è il caso
    delle risposte del modulo).
  - Le ore svolte contano sempre, anche senza "Prev".
Le righe con dati mancanti o non validi sono ignorate e segnalate.
Il riferimento è il preventivo della candidatura: ore per ruolo del gruppo
(sezione [ruoli]) e 95 ore per membro (sezione [impegno]).

Per lo sprint N scrive, nella cartella indicata in [uscita] cartella
(Piano di Progetto):
  sprint_N_consuntivo.tex  ore e costi dello sprint per membro e ruolo,
                           avanzamento per ruolo e tendenza, ore per membro,
                           Burndown di progetto;
  sprint_N_burndown.csv    dati del Burndown (richiede pgfplots nel documento).
e nella cartella indicata in [uscita] cruscotto (Piano di Qualifica):
  cruscotto_processo.tex   metriche di processo dello sprint N con l'esito
                           rispetto alle soglie di [metriche];
  cruscotto_prodotto.tex   metriche di prodotto, con l'indice di Gulpease dei
                           documenti compilati in output/ (serve pdftotext).
  cruscotto_andamento.tex  grafici dell'andamento sprint per sprint delle metriche
                           non cumulative, con i dati in cruscotto_andamento.csv.
L'RSI confronta i requisiti dell'Analisi dei Requisiti nel ramo di [requisiti]
all'inizio e alla fine dello sprint: aggiornare il ramo con git fetch prima di
lanciare lo script.
Le metriche che il registro e GitHub non permettono di ricavare risultano N.D.;
SPI, CPI e TCR lo sono finché non è compilata la colonna "Prev".
I file si possono rigenerare quante volte serve: vengono sovrascritti.

Requisiti: Python 3.11+, connessione a Internet (il foglio del registro deve
essere visibile a chi ha il link) e GitHub CLI (`gh`) autenticato, per le
metriche sulle pull request. Per il Gulpease serve
pdftotext (Poppler); se manca, la metrica risulta N.D.

Uso, dalla radice del repository:
    python .github/scripts/ore/ore.py 3
    python .github/scripts/ore/ore.py 3 --uscita esempio_ore
"""
import argparse
import csv
import io
import json
import re
import os
import shutil
import subprocess
import sys
import tomllib
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

QUI = Path(__file__).parent
# Percorso del CSV del Burndown visto dal documento che compila (nel Piano di
# Progetto i file generati stanno in chapter/generati/)
PERCORSO_CSV = "chapter/generati"
# Stesso percorso per i file del cruscotto, visti dal Piano di Qualifica
PERCORSO_CSV_QUALIFICA = "chapter/generati"

# Lettura del GitHub Project: non più usata, le ore e le metriche si ricavano dal
# registro (vedi leggi_registro). Riguarda QUERY, interroga, leggi_project e filtro_vista.
QUERY = """
query($org: String!, $num: Int!, $campo: String!, $dopo: String) {
  organization(login: $org) {
    projectV2(number: $num) {
      field(name: $campo) {
        ... on ProjectV2IterationField {
          configuration {
            iterations { title startDate duration }
            completedIterations { title startDate duration }
          }
        }
      }
      views(first: 50) { nodes { name filter } }
      items(first: 100, after: $dopo) {
        pageInfo { hasNextPage endCursor }
        nodes {
          content {
            ... on Issue { number title closedAt stateReason assignees(first: 10) { nodes { login } } }
          }
          fieldValues(first: 30) {
            nodes {
              ... on ProjectV2ItemFieldIterationValue { title field { ... on ProjectV2FieldCommon { name } } }
              ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2FieldCommon { name } } }
              ... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2FieldCommon { name } } }
            }
          }
        }
      }
    }
  }
}
"""


# ============================ LETTURA DATI ============================

def trova_gh():
    for candidato in (os.environ.get("GH"), shutil.which("gh"),
                      r"C:\Program Files\GitHub CLI\gh.exe"):
        if candidato and Path(candidato).exists():
            return candidato
    sys.exit("GitHub CLI (gh) non trovato: installalo o indica il percorso nella variabile GH.")


def interroga(gh, org, num, campo_sprint, dopo=None):
    comando = [gh, "api", "graphql", "-f", f"query={QUERY}", "-F", f"org={org}",
               "-F", f"num={num}", "-F", f"campo={campo_sprint}"]
    if dopo:
        comando += ["-F", f"dopo={dopo}"]
    r = subprocess.run(comando, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"Errore nella lettura del Project:\n{r.stderr}")
    return json.loads(r.stdout)["data"]["organization"]["projectV2"]


def leggi_project(conf):
    gh = trova_gh()
    p, campi = conf["project"], conf["campi"]
    sprint, issue, dopo = {}, [], None
    while True:
        dati = interroga(gh, p["organizzazione"], p["numero"], campi["sprint"], dopo)
        if not sprint:
            c = dati["field"]["configuration"]
            for it in c["iterations"] + c["completedIterations"]:
                n = int(it["title"].split()[-1])  # "Sprint 3" -> 3
                inizio = date.fromisoformat(it["startDate"])
                sprint[n] = (inizio, inizio + timedelta(days=it["duration"] - 1))
        for nodo in dati["items"]["nodes"]:
            cont = nodo["content"]
            if not cont or "number" not in cont:  # bozze e pull request
                continue
            valori = {}
            for v in nodo["fieldValues"]["nodes"]:
                if v:
                    valori[v["field"]["name"]] = v.get("title") or v.get("name") or v.get("number")
            issue.append({
                "numero": cont["number"], "titolo": cont["title"],
                "assegnatari": [a["login"] for a in cont["assignees"]["nodes"]],
                "sprint": valori.get(campi["sprint"]), "ruolo": valori.get(campi["ruolo"]),
                "ore": valori.get(campi["ore_effettive"]),
                "rendicontare": valori.get(campi["rendicontare"]),
                "verificatore": valori.get(campi["verificatore"]),
                "ore_verifica": valori.get(campi["ore_verifica"]),
                "ore_preventivate": valori.get(campi.get("ore_preventivate", "")),
                # Data di chiusura, solo per le issue completate (non per quelle "not planned")
                "chiusa": (date.fromisoformat(cont["closedAt"][:10])
                           if cont.get("closedAt") and cont.get("stateReason") == "COMPLETED" else None),
                "valori": valori,
            })
        pagine = dati["items"]["pageInfo"]
        if not pagine["hasNextPage"]:
            break
        dopo = pagine["endCursor"]
    # Vista facoltativa ([project] vista): si contano solo le issue del suo filtro
    nome_vista = p.get("vista")
    if nome_vista:
        viste = {v["name"]: v["filter"] or "" for v in dati["views"]["nodes"]}
        if nome_vista not in viste:
            sys.exit(f"La vista '{nome_vista}' non esiste nel Project (viste: {', '.join(viste)}).")
        noti = {k for i in issue for k in i["valori"]}
        rispetta = filtro_vista(viste[nome_vista], noti)
        issue = [i for i in issue if rispetta(i)]
        print(f"Vista '{nome_vista}' (filtro: {viste[nome_vista] or 'nessuno'}): {len(issue)} issue")
    return sprint, issue


def leggi_scheda(foglio, scheda, colonne):
    """Righe non vuote di una scheda del foglio Google, come coppie (numero di riga, valori).
    colonne: chiave usata dallo script -> nome della colonna nella scheda."""
    indirizzo = f"https://docs.google.com/spreadsheets/d/{foglio}/export?format=csv&gid={scheda}"
    try:
        with urllib.request.urlopen(indirizzo, timeout=30) as risposta:
            # Se il foglio non è condiviso, Google risponde con la pagina di accesso (HTML)
            if risposta.headers.get_content_type() != "text/csv":
                sys.exit("Il registro delle ore non è leggibile: il foglio deve essere visibile "
                         "a chiunque abbia il link.")
            testo = risposta.read().decode("utf-8-sig")
    except OSError as e:
        sys.exit(f"Errore nella lettura del registro delle ore: {e}")
    lettore = csv.DictReader(io.StringIO(testo, newline=""))
    mancanti = [c for c in colonne.values() if c not in (lettore.fieldnames or [])]
    if mancanti:
        sys.exit(f"Nel foglio delle ore (gid {scheda}) mancano le colonne: {', '.join(mancanti)}.")
    righe = []
    for n, valori in enumerate(lettore, start=2):  # la riga 1 è l'intestazione
        r = {k: (valori[c] or "").strip() for k, c in colonne.items()}
        if any(r.values()):
            righe.append((n, r))
    return righe


def leggi_sprint(conf):
    """Date degli sprint ([calendario]): numero -> (inizio, fine)."""
    cal = conf["calendario"]
    righe = leggi_scheda(conf["registro"]["foglio"], cal["scheda"],
                         {k: cal[k] for k in ("sprint", "inizio", "fine")})
    try:
        return {int(r["sprint"]): (date.fromisoformat(r["inizio"]), date.fromisoformat(r["fine"]))
                for _, r in righe}
    except ValueError as e:
        sys.exit(f"Date degli sprint non valide nel foglio delle ore: {e}")


def leggi_registro(conf, sprint, avvisi):
    """Righe valide del registro delle ore ([registro]), con i minuti convertiti in ore (0 se
    mancano) e lo sprint ricavato dalla data. "completata" è lo sprint in cui è stata svolta
    un'attività pianificata, None se non lo è ancora. Le righe non valide sono ignorate e
    segnalate in avvisi."""
    reg = conf["registro"]
    colonne = {k: reg[k] for k in ("data", "persona", "ruolo", "preventivo", "minuti",
                                   "descrizione", "issue")}
    login = {nome: l for l, nome in conf["membri"].items()}  # nome -> login
    righe = []
    for n, r in leggi_scheda(reg["foglio"], reg["scheda"], colonne):
        rif = f"registro, riga {n} ({r['issue'] or 'senza issue'} {r['descrizione']})"
        try:
            giorno = date.fromisoformat(r["data"])
        except ValueError:
            avvisi.append(f"{rif}: data mancante o non valida ('{r['data']}'), ignorata"); continue
        s = next((k for k, (inizio, fine) in sprint.items() if inizio <= giorno <= fine), None)
        valido = lambda x: not x or (re.fullmatch(r"[0-9]+", x) and int(x) > 0)
        if not valido(r["preventivo"]):  # i minuti svolti contano comunque
            avvisi.append(f"{rif}: {reg['preventivo']} non valido ('{r['preventivo']}'), non considerato")
            r["preventivo"] = ""
        if s is None:
            avvisi.append(f"{rif}: la data {giorno} non cade in nessuno sprint, ignorata")
        elif r["persona"] not in login:
            avvisi.append(f"{rif}: persona '{r['persona']}' non presente in [membri], ignorata")
        elif r["ruolo"] not in conf["ruoli"]:
            avvisi.append(f"{rif}: ruolo '{r['ruolo']}' non presente in [ruoli], ignorata")
        elif not valido(r["minuti"]):
            avvisi.append(f"{rif}: {reg['minuti']} non valido ('{r['minuti']}'), ignorata")
        elif not r["preventivo"] and not r["minuti"]:
            avvisi.append(f"{rif}: mancano sia {reg['preventivo']} sia {reg['minuti']}, ignorata")
        else:
            righe.append({"riga": n, "data": giorno, "sprint": s, "membro": login[r["persona"]],
                          "ruolo": r["ruolo"], "prev": int(r["preventivo"] or 0) / 60,
                          "ore": int(r["minuti"] or 0) / 60, "descrizione": r["descrizione"],
                          "issue": r["issue"], "completata": s if r["minuti"] else None})

    # Una riga svolta senza Prev (risposta del modulo) completa l'ultima attività pianificata
    # entro la sua data con stessa persona, ruolo e issue
    for r in righe:
        r["senza_prev"] = not r["prev"]
        if r["prev"] or not r["issue"]:
            continue
        piano = [p for p in righe if p["prev"] and p["data"] <= r["data"]
                 and all(p[k] == r[k] for k in ("membro", "ruolo", "issue"))]
        if piano:
            p = max(piano, key=lambda p: p["data"])
            p["completata"] = min(p["completata"] or r["sprint"], r["sprint"])
            r["senza_prev"] = False
    return righe


def filtro_vista(testo, campi_noti):
    """Traduce il filtro di una vista del Project in una funzione issue -> bool.
    Gestisce solo i filtri sui campi: campo:valore (anche "tra virgolette" e
    con più valori separati da virgola), -campo:valore, no:campo, has:campo,
    assignee:login. Per il resto si ferma, invece di contare issue sbagliate."""
    def chiave(nome):
        return nome.lower().replace(" ", "-")

    condizioni = []
    for neg, qual, val in re.findall(r'(-?)([\w-]+):("[^"]*"|\S+)', testo):
        valori = [v.strip('"').lower() for v in re.findall(r'"[^"]*"|[^,]+', val)]
        condizioni.append((neg == "-", qual.lower(), valori))
    resto = re.sub(r'-?[\w-]+:("[^"]*"|\S+)', "", testo).strip()
    noti = {chiave(c) for c in campi_noti} | {"assignee", "no", "has"}
    if resto or any(q not in noti or any(v.startswith("@") for v in vv) for _, q, vv in condizioni):
        sys.exit(f"Filtro della vista non gestito dallo script: {testo}")

    def rispetta(i):
        campi = {chiave(k): str(v).lower() for k, v in i["valori"].items()}
        for neg, qual, valori in condizioni:
            if qual == "assignee":
                ok = any(a.lower() in valori for a in i["assegnatari"])
            elif qual in ("no", "has"):
                presenti = [chiave(v) in campi for v in valori]
                ok = any(presenti) if qual == "has" else not all(presenti)
            else:
                ok = campi.get(qual) in valori
            if ok == neg:
                return False
        return True
    return rispetta


def leggi_pull_request(repository):
    """Pull request unite in main, con le revisioni (per PR Resolution Time e Review Coverage)."""
    r = subprocess.run([trova_gh(), "pr", "list", "--repo", repository, "--state", "merged",
                        "--base", "main", "--limit", "1000",
                        "--json", "number,author,createdAt,mergedAt,reviews"],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"Errore nella lettura delle pull request:\n{r.stderr}")
    pr = []
    for p in json.loads(r.stdout):
        autore = (p.get("author") or {}).get("login")
        pr.append({
            "numero": p["number"],
            "aperta": datetime.fromisoformat(p["createdAt"].replace("Z", "+00:00")),
            "unita": datetime.fromisoformat(p["mergedAt"].replace("Z", "+00:00")),
            # Approvata da un membro diverso dall'autore
            "approvata": any(v["state"] == "APPROVED" and (v.get("author") or {}).get("login") != autore
                             for v in p.get("reviews") or []),
        })
    return pr


def requisiti_al(conf_req, giorno):
    """Requisiti (codice -> descrizione) presenti nel ramo indicato alla fine del giorno dato,
    letti dalle tabelle dei file .tex della cartella dei requisiti. {} se il ramo non li aveva."""
    radice = QUI.parents[2]
    rif = subprocess.run(["git", "rev-list", "-1", "--first-parent", f"--before={giorno} 23:59:59",
                          conf_req["ramo"]], cwd=radice, capture_output=True, text=True).stdout.strip()
    if not rif:
        return {}
    cartella = conf_req["cartella"].rstrip("/") + "/"
    file = subprocess.run(["git", "ls-tree", "--name-only", rif, cartella], cwd=radice,
                          capture_output=True, text=True, encoding="utf-8").stdout.split("\n")
    requisiti = {}
    for nome in (x for x in file if x.endswith(".tex")):
        testo = subprocess.run(["git", "show", f"{rif}:{nome}"], cwd=radice,
                               capture_output=True).stdout.decode("utf-8", "replace")
        for codice, descrizione in re.findall(
                r"\\mbox\{(R\d+-[A-Z]-[A-Za-z]+)\}\s*&[^&]*&\s*([^&]*)&", testo):
            requisiti[codice] = re.sub(r"\s+", " ", descrizione).strip()
    return requisiti


def stabilita_requisiti(conf_req, inizio, fine):
    """RSI: quota dei requisiti di fine sprint che esistevano già, identici, all'inizio dello
    sprint. None se all'inizio non c'erano requisiti nel ramo (nessun termine di confronto)."""
    prima = requisiti_al(conf_req, inizio - timedelta(days=1))
    dopo = requisiti_al(conf_req, fine)
    if not prima or not dopo:
        return None
    return sum(prima.get(c) == d for c, d in dopo.items()) / len(dopo)


def gulpease(pdf):
    """Indice di Gulpease del testo discorsivo di un PDF (servono i paragrafi di almeno
    15 parole: tabelle, indici ed elenchi di codici altererebbero il conteggio delle frasi).
    Restituisce None se il PDF o pdftotext non sono disponibili."""
    programma = shutil.which("pdftotext")
    if not programma or not Path(pdf).exists():
        return None
    testo = subprocess.run([programma, "-enc", "UTF-8", str(pdf), "-"],
                           capture_output=True).stdout.decode("utf-8", "replace")
    parola = r"[A-Za-zÀ-ÿ]+"
    paragrafi = [re.sub(r"\s+", " ", x).strip() for x in re.split(r"\n\s*\n", testo)]
    prosa = " ".join(x for x in paragrafi if len(re.findall(parola, x)) >= 15
                     and re.search(r"[a-zà-ÿ][.!?]( |$)", x) and ". . ." not in x)
    parole = re.findall(parola, prosa)
    if not parole:
        return None
    frasi = len(re.findall(r"[a-zà-ÿ)][.!?;](?= |$)", prosa)) or 1
    return 89 + (300 * frasi - 10 * sum(map(len, parole))) / len(parole)


# ============================ FORMATTAZIONE ============================

def num(x):
    s = f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def euro(x):
    # Il simbolo è scritto sempre in Latin Modern (come nel preventivo), qualunque
    # sia il font del documento: con il font T1 predefinito \texteuro ha una forma diversa.
    return num(x) + " {\\fontfamily{lmr}\\selectfont\\texteuro}"


def perc(x):
    return num(100 * x) + "\\%"


def intervalli(numeri):
    """Numeri crescenti in forma compatta: [2, 3, 4, 7] -> "2-4, 7"."""
    gruppi = []
    for n in numeri:
        if gruppi and n == gruppi[-1][1] + 1:
            gruppi[-1][1] = n
        else:
            gruppi.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in gruppi)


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


def tabella_mobile(colonne, intestazione, righe, didascalia, etichetta):
    """Tabella in ambiente table, con la didascalia sopra (stile del Piano di Qualifica)."""
    t = ["\\begin{table}[htbp]", "\t\\centering", f"\t\\caption{{{didascalia}}}",
         f"\t\\label{{{etichetta}}}", "\t\\small", f"\t\\begin{{tabular}}{{{colonne}}}",
         "\t\t\\hline", "\t\t\\rowcolor[gray]{0.88}",
         "\t\t" + " & ".join(grassetto(h) for h in intestazione) + " \\\\", "\t\t\\hline"]
    t += ["\t\t" + " & ".join(r) + " \\\\ \\hline" for r in righe]
    t += ["\t\\end{tabular}", "\\end{table}"]
    return "\n".join(t)


def esito(valore, soglie):
    """O (ottimale), A (accettabile) o N (non accettabile) rispetto alle soglie
    di [metriche]: con verso "alto" sono migliori i valori alti, con "basso" quelli bassi."""
    if valore is None:
        return "N.D."
    meglio = (lambda x, s: x >= s) if soglie["verso"] == "alto" else (lambda x, s: x <= s)
    if meglio(round(valore, 4), soglie["ottimale"]):
        return "O"
    return "A" if meglio(round(valore, 4), soglie["accettabile"]) else "N"


# ============================== PROGRAMMA ==============================

def main():
    arg = argparse.ArgumentParser(description="Genera il consuntivo di uno sprint.")
    arg.add_argument("sprint", type=int, help="numero dello sprint")
    arg.add_argument("--uscita", help="cartella di uscita (predefinita: [uscita] di pianificazione.toml)")
    a = arg.parse_args()
    N = a.sprint
    sys.stdout.reconfigure(encoding="utf-8")

    conf = tomllib.loads((QUI / "pianificazione.toml").read_text(encoding="utf-8"))
    RUOLI = [(nome, r["sigla"], r["tariffa"], r["ore_totali"]) for nome, r in conf["ruoli"].items()]
    SIGLA = {r: s for r, s, _, _ in RUOLI}
    TARIFFA = {r: t for r, _, t, _ in RUOLI}
    MEMBRI = conf["membri"]  # login -> nome
    ORE_MEMBRO = conf["impegno"]["ore_per_membro"]
    LEGENDA = ", ".join(f"{s} = {r}" for r, s, _, _ in RUOLI)
    uscita = Path(a.uscita or conf["uscita"]["cartella"])
    uscita.mkdir(parents=True, exist_ok=True)

    SPRINT = leggi_sprint(conf)
    if N not in SPRINT:
        sys.exit(f"Lo Sprint {N} non esiste nel foglio delle ore (sprint trovati: {sorted(SPRINT)}).")
    ULTIMO = max(SPRINT)
    INIZIO_PROGETTO, FINE_PROGETTO = SPRINT[min(SPRINT)][0], SPRINT[ULTIMO][1]

    # --- Raccolta delle ore dal registro: (sprint, login, ruolo) -> ore
    avvisi = []
    ore = defaultdict(float)
    attivita = []  # righe del registro dello sprint N
    REGISTRO = leggi_registro(conf, SPRINT, avvisi)
    for r in REGISTRO:
        if not r["ore"]:  # attività pianificata, non ancora svolta
            continue
        ore[(r["sprint"], r["membro"], r["ruolo"])] += r["ore"]
        if r["sprint"] == N:
            attivita.append((r["issue"], r["descrizione"], r["membro"], r["ruolo"], r["ore"]))

    def cumulate(fino_a, m=None, r=None):
        return sum(h for (s, mm, rr), h in ore.items()
                   if s <= fino_a and (m is None or mm == m) and (r is None or rr == r))

    parti = ["% FILE GENERATO DA .github/scripts/ore/ore.py: non modificare a mano."]

    totale_sprint = sum(x[4] for x in attivita)

    # 1. Ore e costi dello sprint per membro e ruolo
    righe, tot_ruolo = [], defaultdict(float)
    for m, nome in MEMBRI.items():
        riga, tot = [nome], 0
        for r, *_ in RUOLI:
            h = ore[(N, m, r)]
            riga.append(num(h) if h else "--"); tot += h; tot_ruolo[r] += h
        riga.append(grassetto(num(tot))); righe.append(riga)
    righe.append([grassetto("Ore")] + [grassetto(num(tot_ruolo[r])) for r, *_ in RUOLI]
                 + [grassetto(num(sum(tot_ruolo.values())))])
    righe.append([grassetto("Costo")] + [euro(tot_ruolo[r] * TARIFFA[r]) for r, *_ in RUOLI]
                 + [grassetto(euro(sum(tot_ruolo[r] * TARIFFA[r] for r in tot_ruolo)))])
    parti += ["\\subparagraph{Ore dello sprint}",
              tabella("|l|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Totale"], righe,
                      f"Ore e costi per membro e ruolo nello Sprint {N}", f"tab:sprint_{N}_ore", LEGENDA)]

    # 2. Avanzamento rispetto al preventivo, per ruolo
    righe = []
    for r, s, t, o in RUOLI:
        usate = cumulate(N, r=r)
        righe.append([r, num(o), num(usate), num(o - usate), perc(usate / o), euro((o - usate) * t)])
    tot_prev = sum(o for *_, o in RUOLI)
    tot_usate = cumulate(N)
    costo_residuo = sum((o - cumulate(N, r=r)) * t for r, _, t, o in RUOLI)
    righe.append([grassetto("Totale"), grassetto(num(tot_prev)), grassetto(num(tot_usate)),
                  grassetto(num(tot_prev - tot_usate)), grassetto(perc(tot_usate / tot_prev)),
                  grassetto(euro(costo_residuo))])
    parti += ["\\subparagraph{Avanzamento rispetto al preventivo}",
              tabella("|l|r|r|r|r|r|", ["Ruolo", "Ore prev.", "Ore consumate", "Ore residue",
                                        "\\% consumata", "Costo residuo"], righe,
                      f"Avanzamento per ruolo al termine dello Sprint {N}", f"tab:sprint_{N}_avanzamento")]

    # Tendenza: tempo trascorso contro ore consumate, proiezione lineare
    giorni_tot = (FINE_PROGETTO - INIZIO_PROGETTO).days + 1
    quota_tempo = ((SPRINT[N][1] - INIZIO_PROGETTO).days + 1) / giorni_tot
    proiezione = tot_usate / quota_tempo
    parti += [
        f"Al termine dello Sprint {N} è trascorso il {perc(quota_tempo)} della durata del progetto "
        f"e sono state consumate {num(tot_usate)} ore, pari al {perc(tot_usate / tot_prev)} del preventivo. "
        f"Mantenendo il ritmo attuale, al termine del progetto il gruppo avrebbe svolto circa "
        f"{num(proiezione)} ore sulle {num(tot_prev)} preventivate"
        + (", con un ritardo da recuperare negli sprint successivi." if proiezione < tot_prev
           else ", con il rischio di superare il preventivo.")]

    # 3. Ore svolte da ciascun membro dall'inizio del progetto e residuo sulle 95
    righe, col = [], defaultdict(float)
    for m, nome in MEMBRI.items():
        riga, tot = [nome], 0
        for r, *_ in RUOLI:
            h = cumulate(N, m, r)
            riga.append(num(h) if h else "--"); tot += h; col[r] += h
        riga += [grassetto(num(tot)), num(ORE_MEMBRO - tot)]; righe.append(riga)
    righe.append([grassetto("Totale")] + [grassetto(num(col[r])) for r, *_ in RUOLI]
                 + [grassetto(num(tot_usate)), grassetto(num(ORE_MEMBRO * len(MEMBRI) - tot_usate))])
    parti += ["\\subparagraph{Ore per membro}",
              tabella("|l|r|r|r|r|r|r|r|r|", ["Membro"] + [s for _, s, _, _ in RUOLI] + ["Svolte", "Residue"],
                      righe, f"Ore svolte per membro e ruolo dall'inizio del progetto e ore residue "
                      f"sulle {ORE_MEMBRO} individuali, al termine dello Sprint {N}",
                      f"tab:sprint_{N}_ore_membro", LEGENDA)]

    # 4. Burndown di progetto
    csv = ["sprint,residue,ideale,proiezione"]
    media = tot_usate / N
    for s in range(0, ULTIMO + 1):
        g = 0 if s == 0 else (SPRINT[s][1] - INIZIO_PROGETTO).days + 1
        ideale = tot_prev * (1 - g / giorni_tot)
        residue = f"{tot_prev - cumulate(s):.2f}" if s <= N else "nan"
        proj = f"{max(tot_prev - media * s, 0):.2f}" if s >= N else "nan"
        csv.append(f"{s},{residue},{ideale:.2f},{proj}")
    (uscita / f"sprint_{N}_burndown.csv").write_text("\n".join(csv) + "\n", encoding="utf-8")
    f = f"{PERCORSO_CSV}/sprint_{N}_burndown.csv"
    parti += ["\\subparagraph{Burndown}",
              "\\begin{center}\n\\begin{tikzpicture}\n"
              "\\begin{axis}[width=0.9\\textwidth, height=6.5cm, xlabel={Sprint}, ylabel={Ore residue},"
              f" xmin=0, xmax={ULTIMO}, ymin=0, xtick={{0,...,{ULTIMO}}}, grid=major, legend pos=north east,"
              " unbounded coords=jump]\n"
              f"\\addplot[thick, blue, mark=*] table[x=sprint, y=residue, col sep=comma] {{{f}}};\n"
              f"\\addplot[dashed, gray] table[x=sprint, y=ideale, col sep=comma] {{{f}}};\n"
              f"\\addplot[dotted, thick, orange] table[x=sprint, y=proiezione, col sep=comma] {{{f}}};\n"
              "\\legend{Effettivo, Ideale, Proiezione}\n\\end{axis}\n\\end{tikzpicture}\n"
              f"\\captionof{{figure}}{{Ore residue del progetto al termine dello Sprint {N}}}\n"
              f"\\label{{fig:sprint_{N}_burndown}}\n\\end{{center}}"]

    (uscita / f"sprint_{N}_consuntivo.tex").write_text("\n\n".join(parti) + "\n", encoding="utf-8")

    print(f"Sprint {N}: {len(attivita)} attività, {num(totale_sprint)} ore nello sprint, "
          f"{num(tot_usate)} ore dall'inizio del progetto. File scritti in {uscita}")

    # ===================== CRUSCOTTO DEL PIANO DI QUALIFICA =====================
    # Metriche di processo e di prodotto al termine dello sprint N, con l'esito
    # rispetto alle soglie di [metriche] (le stesse del Piano di Qualifica), e
    # andamento sprint per sprint delle metriche non cumulative.
    # Ogni metrica di [metriche] ha un "id" che dice allo script come calcolarla:
    # i codici (MPC-n, MPD-n) si possono rinumerare senza toccare il codice.
    METRICHE = conf["metriche"]
    CODICE = {m["id"]: c for c, m in METRICHE.items()}
    uscita_q = Path(a.uscita or conf["uscita"]["cruscotto"])
    uscita_q.mkdir(parents=True, exist_ok=True)

    # Attività pianificate: righe del registro con il preventivo
    PIANIFICATE = [r for r in REGISTRO if r["prev"]]
    completata = lambda r, s: r["completata"] is not None and r["completata"] <= s
    senza_prev = [r["riga"] for r in REGISTRO if r["senza_prev"] and r["sprint"] <= N]
    if senza_prev:
        avvisi.append(f"registro, attività senza '{conf['registro']['preventivo']}', non contate come "
                      f"pianificate in SPI, CPI e TCR: {len(senza_prev)} (righe {intervalli(senza_prev)})")
    PR = leggi_pull_request(conf["project"]["repository"])

    def misura(s):
        """Valori delle metriche di processo al termine dello sprint s (id -> valore o None)."""
        inizio, fine = SPRINT[s]
        v = {}
        # SPI e CPI, cumulati dall'inizio del progetto:
        # PV = ore preventivate delle attività pianificate fino allo sprint s,
        # EV = ore preventivate di quelle completate entro lo sprint s,
        # AC = ore svolte fino allo sprint s.
        fino_a_s = [r for r in PIANIFICATE if r["sprint"] <= s]
        pv = sum(r["prev"] for r in fino_a_s)
        ev = sum(r["prev"] for r in fino_a_s if completata(r, s))
        ac = cumulate(s)
        v["spi"] = ev / pv if pv else None
        v["cpi"] = ev / ac if pv and ac else None
        # RSI: requisiti dell'Analisi dei Requisiti invariati nello sprint s
        v["rsi"] = stabilita_requisiti(conf["requisiti"], inizio, fine)
        # TCR: attività pianificate nello sprint s completate entro la sua fine (non cumulativo)
        dello_sprint = [r for r in PIANIFICATE if r["sprint"] == s]
        v["tcr"] = (sum(completata(r, s) for r in dello_sprint) / len(dello_sprint)
                    if dello_sprint else None)
        # PRRT e RC: pull request unite in main durante lo sprint s
        pr = [p for p in PR if inizio <= p["unita"].date() <= fine]
        v["prrt"] = (sum((p["unita"] - p["aperta"]).total_seconds() for p in pr) / 86400 / len(pr)
                     if pr else None)
        v["rc"] = sum(p["approvata"] for p in pr) / len(pr) if pr else None
        return v

    def conformita(v):
        """QMCR: metriche misurate (escluso il QMCR stesso) che rispettano la soglia accettabile."""
        misurate = [k for k, x in v.items() if x is not None and k != "qmcr" and k in CODICE]
        return (sum(esito(v[k], METRICHE[CODICE[k]]) in ("O", "A") for k in misurate) / len(misurate)
                if misurate else None)

    valori = misura(N)

    # Indice di Gulpease medio dei documenti compilati in output/ (solo per lo sprint N:
    # i PDF sono quelli attuali, non quelli di fine sprint)
    indici = {doc: gulpease(pdf) for doc, pdf in conf["gulpease"].items()}
    misurati = {d: g for d, g in indici.items() if g is not None}
    valori["gulpease"] = sum(misurati.values()) / len(misurati) if misurati else None
    for d in indici:
        if indici[d] is None:
            avvisi.append(f"Gulpease non calcolato per {d} (manca il PDF o pdftotext)")
    # Requisiti soddisfatti e altre metriche non ricavabili dai dati: N.D.
    for m in METRICHE.values():
        valori.setdefault(m["id"], None)
    valori["qmcr"] = conformita(valori)

    def formatta(m, x):
        if x is None:
            return "N.D."
        unita = m.get("unita", "")
        if unita == "%":
            return f"{100 * x:.0f}\\%"
        if unita == "giorni":
            return num(x) + " giorni"
        return num(x)

    def tabella_metriche(prefisso, didascalia, etichetta):
        righe = [[c, m["nome"], formatta(m, valori[m["id"]]), esito(valori[m["id"]], m)]
                 for c, m in METRICHE.items() if c.startswith(prefisso)]
        return tabella_mobile("|c|p{5.5cm}|c|c|", ["Codice", "Metrica", "Valore rilevato", "Esito"],
                              righe, didascalia, etichetta)

    intestazione = "% FILE GENERATO DA .github/scripts/ore/ore.py: non modificare a mano."
    (uscita_q / "cruscotto_processo.tex").write_text("\n\n".join([
        intestazione,
        tabella_metriche("MPC", f"Riepilogo delle metriche di qualità di processo (Sprint {N})",
                         "tab:cruscotto-processo")]) + "\n", encoding="utf-8")
    dettaglio = ", ".join(f"\\textit{{{tex(d)}}} {g:.1f}".replace(".", ",") for d, g in
                          sorted(misurati.items(), key=lambda x: -x[1]))
    (uscita_q / "cruscotto_prodotto.tex").write_text("\n\n".join([
        intestazione,
        tabella_metriche("MPD", f"Riepilogo delle metriche di qualità di prodotto (Sprint {N})",
                         "tab:cruscotto-prodotto")]
        + ([f"Indice di Gulpease dei singoli documenti: {dettaglio}."] if dettaglio else [])) + "\n",
        encoding="utf-8")

    # Andamento sprint per sprint delle metriche non cumulative ("storico = true" in [metriche]).
    # Il QMCR degli sprint precedenti considera solo le metriche di processo.
    storiche = [(c, m) for c, m in METRICHE.items() if m.get("storico")]
    storia = {}
    for s in range(1, N + 1):
        v = valori if s == N else misura(s)
        if s != N:
            v["qmcr"] = conformita(v)
        storia[s] = v
    csv = ["sprint," + ",".join(m["id"] for _, m in storiche)]
    for s in range(1, N + 1):
        riga = []
        for _, m in storiche:
            x = storia[s].get(m["id"])
            riga.append("nan" if x is None else f"{100 * x:.1f}" if m.get("unita") == "%" else f"{x:.2f}")
        csv.append(f"{s}," + ",".join(riga))
    (uscita_q / "cruscotto_andamento.csv").write_text("\n".join(csv) + "\n", encoding="utf-8")

    f = f"{PERCORSO_CSV_QUALIFICA}/cruscotto_andamento.csv"
    asse = (f"xmin=1, xmax={max(N, 2)}, xtick={{1,...,{max(N, 2)}}}, xlabel={{Sprint}}, grid=major, "
            "unbounded coords=jump, width=0.9\\textwidth, height=6cm")
    colori = ["blue", "red", "teal", "orange", "violet"]

    def grafico(elenco, opzioni, didascalia, etichetta, soglie=()):
        righe = ["\\begin{figure}[htbp]", "\t\\centering", "\t\\begin{tikzpicture}",
                 f"\t\\begin{{axis}}[{asse}, {opzioni}, legend pos=outer north east, legend cell align=left]"]
        for k, (c, m) in enumerate(elenco):
            righe.append(f"\t\\addplot[thick, mark=*, {colori[k % len(colori)]}] table[x=sprint, "
                         f"y={m['id']}, col sep=comma] {{{f}}};")
            righe.append(f"\t\\addlegendentry{{{c} {m['nome'].split('(')[-1].rstrip(')')}}}")
        for valore, nome in soglie:
            righe.append(f"\t\\addplot[dashed, gray, domain=1:{max(N, 2)}] {{{valore}}};")
            righe.append(f"\t\\addlegendentry{{{nome}}}")
        righe += ["\t\\end{axis}", "\t\\end{tikzpicture}", f"\t\\caption{{{didascalia}}}",
                  f"\t\\label{{{etichetta}}}", "\\end{figure}"]
        return "\n".join(righe)

    # Le metriche senza alcun valore negli sprint considerati non vengono disegnate:
    # una serie vuota sfaserebbe colori e legenda del grafico.
    con_dati = [(c, m) for c, m in storiche
                if any(storia[s].get(m["id"]) is not None for s in storia)]
    percentuali = [(c, m) for c, m in con_dati if m.get("unita") == "%"]
    giorni = [(c, m) for c, m in con_dati if m.get("unita") == "giorni"]
    parti_a = [intestazione]
    if percentuali:
        parti_a.append(grafico(percentuali, "ymin=0, ymax=105, ylabel={Valore (\\%)}",
                               f"Andamento delle metriche di processo non cumulative (Sprint 1--{N})",
                               "fig:cruscotto-andamento"))
    for c, m in giorni:
        parti_a.append(grafico([(c, m)], "ymin=0, ylabel={Giorni}",
                               f"Andamento del {m['nome']} (Sprint 1--{N})",
                               f"fig:cruscotto-{m['id']}",
                               [(m["accettabile"], "Soglia accettabile"), (m["ottimale"], "Soglia ottimale")]))
    (uscita_q / "cruscotto_andamento.tex").write_text("\n\n".join(parti_a) + "\n", encoding="utf-8")

    print(f"Cruscotto dello Sprint {N}: " + ", ".join(
        f"{c} {formatta(m, valori[m['id']])}" for c, m in METRICHE.items() if valori[m["id"]] is not None)
        + f". File scritti in {uscita_q}")
    if avvisi:
        print(f"\n{len(avvisi)} avvisi (dati mancanti o non conteggiati):")
        for x in avvisi:
            print("  - " + x)


if __name__ == "__main__":
    main()
