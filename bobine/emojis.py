"""Émojis automatiques (façon Submagic) : un émoji au-dessus d'une phrase quand elle contient un mot clé.
Images Twemoji (CC-BY 4.0) dans assets/emoji/<code>.png. Recherche par début de mot, sans accents."""
import unicodedata

# (débuts de mots, émoji) : le premier qui correspond gagne ; les débuts courts (≤ 3 lettres) doivent être le mot entier
KEYWORDS = [
    (("argent", "fric", "thune", "euro", "dollar", "riche", "pay", "salaire", "€"), "1f4b0"),
    (("cher", "prix", "coût", "cout", "dépens", "depens", "achet"), "1f4b8"),
    (("feu", "chaud", "brûl", "brul", "incendi"), "1f525"),
    (("mort", "mourir", "meurt", "tué", "tue", "crev"), "1f480"),
    (("mdr", "lol", "rire", "rigol", "drôle", "drole", "marrant"), "1f602"),
    (("police", "flic", "keuf", "gendarm"), "1f693"),
    (("voiture", "caisse", "bagnole", "auto"), "1f697"),
    (("jamais", "interdit", "faux", "erreur"), "274c"),
    (("parfait", "valid", "correct", "réussi", "reussi"), "2705"),
    (("incroyable", "dingue", "ouf", "fou", "folle", "wow", "choqu", "hallucin"), "1f92f"),
    (("peur", "flipp", "effray", "horreur"), "1f631"),
    (("amour", "aime", "adore", "cœur", "coeur", "love"), "2764"),
    (("temps", "heure", "minute", "seconde", "retard", "vite", "rapide"), "23f0"),
    (("gagn", "victoire", "champion", "trophée", "trophee", "premier"), "1f3c6"),
    (("perdu", "perdre", "triste", "pleur", "dommage"), "1f62d"),
    (("attention", "danger", "prudent", "risque"), "26a0"),
    (("idée", "idee", "astuce", "conseil", "secret", "truc"), "1f4a1"),
    (("pourquoi", "question", "quoi"), "2753"),
    (("travail", "boulot", "taf", "bosser", "bureau", "réunion", "reunion", "client"), "1f4bc"),
    (("manger", "faim", "bouffe", "repas", "burger", "pizza", "resto"), "1f354"),
    (("dormir", "fatigu", "sommeil", "nuit", "dodo"), "1f634"),
    (("téléphone", "telephone", "portable", "appel", "appli"), "1f4f1"),
    (("maison", "chez", "appart"), "1f3e0"),
    (("musique", "chanson", "son"), "1f3b5"),
    (("jeu", "jouer", "joue", "partie", "game", "gamer"), "1f3ae"),
    (("foot", "sport", "match", "but"), "26bd"),
    (("regard", "vois", "voir", "vu", "écran", "ecran"), "1f440"),
    (("cerveau", "intelligen", "réfléch", "reflech", "pense"), "1f9e0"),
    (("cadeau", "offr", "gratuit", "bonus"), "1f381"),
    (("objectif", "cible", "précis", "precis"), "1f3af"),
    (("monde", "planète", "planete", "pays", "voyage", "avion"), "1f30d"),
    (("fête", "fete", "anniversaire", "bravo", "félicit", "felicit", "enfin"), "1f389"),
    (("fort", "force", "muscle", "puissant", "sport"), "1f4aa"),
    (("photo", "vidéo", "video", "film", "camera", "caméra"), "1f3ac"),
    (("café", "cafe", "matin"), "2615"),
    (("explos", "boom", "bombe", "boum"), "1f4a5"),
    (("problème", "probleme", "urgence", "alerte", "souci"), "1f6a8"),
    (("cool", "stylé", "style", "classe"), "1f60e"),
    (("merci", "please", "pitié", "pitie", "prie"), "1f64f"),
    (("chien", "toutou"), "1f436"),
    (("chat", "minou"), "1f431"),
    (("eau", "pluie", "nager", "mer", "plage"), "1f30a"),
    (("soleil", "été", "ete", "chaleur"), "2600"),
    (("nouveau", "nouvelle", "neuf"), "1f195"),
    (("silence", "chut", "discret"), "1f92b"),
    (("ordinateur", "ordi", "pc", "code", "logiciel"), "1f4bb"),
    (("livre", "lire", "école", "ecole", "apprend", "cours"), "1f4da"),
    (("top", "génial", "genial", "super", "excellent", "magnifique"), "1f525"),
    (("braqu", "vol", "voleur", "banque", "casse", "cambriol"), "1f4b0"),
    (("arme", "flingue", "fusil", "tir", "tirer", "balle", "shoot"), "1f4a5"),
    (("fuir", "fuis", "cours", "courir", "sauve", "partir", "go"), "1f3c3"),
    (("gg", "ez", "facile", "noob", "boss", "niveau", "level"), "1f3ae"),
    (("oh", "quoi", "hein", "sérieux", "serieux", "attends"), "1f62e"),
    (("non",), "274c"),
    (("oui", "ouais", "ok", "exactement", "voilà", "voila"), "2705"),
]


def plain(t):
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn").strip(",.;:!?…«»\"'()")


_INDEX = [(tuple(plain(s) for s in stems), code) for stems, code in KEYWORDS]


def match(word):
    """Code de l'émoji pour ce mot, ou None."""
    w = plain(word)
    if len(w) < 2:
        return None
    for stems, code in _INDEX:
        for s in stems:
            if (w == s) if len(s) <= 3 else w.startswith(s):
                return code
    return None


def pick(project, cues, gap=1.5):
    """Un émoji par phrase au plus : {indice de phrase: (code, indice du mot)}. Jamais le même deux fois de suite,
    et au moins `gap` secondes entre deux émojis, pour ne pas surcharger."""
    out, last_code, last_t = {}, None, -99.0
    for n, cue in enumerate(cues):
        if cue.start - last_t < gap:
            continue
        for i in cue.words:
            code = match(project.words[i].t)
            if code and code != last_code:
                out[n] = (code, i)
                last_code, last_t = code, cue.start
                break
    return out
