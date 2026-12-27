"""LMB - Letra de Música de Búzi.

Funciona no Flet 0.28.3 (o actual) e no Flet 1.1.4 (para o APK).
As diferenças entre as duas versões estão juntas na secção "COMPATIBILIDADE".

Organização: configuração, dados, internet, compatibilidade, aplicação.
"""
import asyncio
import csv
import base64
import difflib
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
from urllib.parse import quote

import flet as ft
import httpx

try:
    from flet_audio import Audio
except ImportError:
    Audio = getattr(ft, "Audio", None)

try:
    import flet_webview as fwv  # janelinha do YouTube (opcional)
except Exception:
    fwv = None


# ===================================================================
# CONFIGURAÇÃO
# ===================================================================

PLANILHA_CSV = ("https://docs.google.com/spreadsheets/d/"
                "1rO0GRW0W4uwOOKbDKDTMoZS37_hRIR3TNEJqqyrJDgs/export?format=csv")
VERSAO = "1.3.0"
LINK_APP = ""       # link para baixar a app (quando houver)
QUANTAS_NOVAS = 10  # músicas no INÍCIO: as últimas linhas da planilha
SEM_LETRA = "Letra ainda não disponível"
A_CARREGAR = "A carregar..."
SEM_PREVIA = "Prévia não disponível"  # só quando a música não tem link
# Há link, mas o vídeo não pode tocar: cada caso diz porquê
PREVIA_SO_APK = "A prévia em vídeo só funciona na app instalada (APK)"
PREVIA_BLOQUEADA = "O YouTube não deixa tocar este vídeo dentro da app"
PREVIA_FALHOU = "Não foi possível abrir o vídeo. Tenta outra vez"
# Mensagens que começam assim são verdes; as outras (problemas) são vermelhas
AVISOS_BONS = ("Letra guardada", "Letra removida", "Letra baixada",
               "Letra copiada", "Convite copiado", "A tocar", "A procurar")

# Janelinha do YouTube
DURACAO_PREVIA = 30  # segundos, sempre
INICIO_PADRAO = 30   # se a coluna "inicio previa" estiver vazia
# O YouTube exige um player com pelo menos 200 x 200
JANELA_LARGURA, VIDEO_ALTURA = 212, 200
JANELA_FUNDO = 48    # distância ao fundo, acima dos botões do Android
# O YouTube exige que a app se identifique: https://<id do pacote Android>
ID_APP = "com.flet.lmb"

# No APK só se pode escrever na pasta indicada pelo Flet.
# No Termux continua a ser a pasta "dados" ao lado deste ficheiro.
PASTA = os.path.join(os.getenv("FLET_APP_STORAGE_DATA")
                     or os.path.dirname(os.path.abspath(__file__)), "dados")

MESES = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho",
         "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]

VERDE, VERMELHO = "#18864B", "#D93025"
TEMAS = {
    "claro": {"fundo": "#FFFFFF", "texto": "#000000", "cinza": "#757575",
              "suave": "#F2F2F2", "cartao": "#F6F6F6", "linha": "#E8E8E8",
              "forte": "#1C1C1C", "sobre_forte": "#FFFFFF"},
    "escuro": {"fundo": "#121212", "texto": "#F2F2F2", "cinza": "#A8A8A8",
               "suave": "#262626", "cartao": "#1E1E1E", "linha": "#333333",
               "forte": "#E8E8E8", "sobre_forte": "#121212"},
}


# ===================================================================
# DADOS (planilha e ficheiros guardados no telefone)
# ===================================================================

def norm(texto):
    t = unicodedata.normalize("NFKD", texto or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip().lower()


def chave(m):
    return f"{norm(m['titulo'])}|{norm(m['cantor'])}"


def link_audio(url):
    """Transforma um link de partilha do Google Drive em link directo."""
    v = re.search(r"drive\.google\.com/(?:file/d/|open\?id=)([\w-]+)", url)
    return f"https://drive.google.com/uc?export=download&id={v[1]}" if v else url


def id_youtube(url):
    """Código do vídeo (youtu.be, /watch, /shorts, /embed e /live)."""
    v = re.search(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/"
                  r"(?:watch\?(?:[^#\s]*&)?v=|shorts/|embed/|live/))"
                  r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", url or "", re.I)
    return v[1] if v else ""


def procurar_link_youtube(dados):
    """Para quando a coluna do link tem outro nome na planilha."""
    colunas = sorted(dados, key=lambda c: not re.search("you|video|previa", c))
    for coluna in colunas:
        valor = dados[coluna]
        # Só células que são apenas um link (não apanha links dentro da letra)
        if len(valor.split()) == 1 and id_youtube(valor):
            return valor
    return ""


def segundo_inicial(valor):
    """Aceita 75 ou 1:15. Vazio ou inválido = INICIO_PADRAO."""
    v = re.fullmatch(r"(?:(\d+):)?(\d+)(?:[.,]\d+)?", (valor or "").strip())
    return int(v[1] or 0) * 60 + int(v[2]) if v else INICIO_PADRAO


def ler_csv(texto):
    # A coluna de visualizações é de controlo interno: nunca é lida pela app.
    campos = {"titulo": "titulo", "cantor": "cantor", "ano": "ano",
              "mes": "mes", "letra original": "letra", "traducao": "traducao",
              "link youtube": "youtube", "link audio": "audio", "capa": "capa",
              "destaque": "destaque", "inicio previa": "inicio"}
    leitor = csv.DictReader(io.StringIO(texto))
    # Se o Google devolver outra página, não apaga a cópia guardada
    if "titulo" not in [norm(c) for c in (leitor.fieldnames or [])]:
        raise ValueError("A planilha não tem a coluna título")
    musicas = []
    for linha in leitor:
        dados = {norm(k): (v or "").strip() for k, v in linha.items() if k}
        for nome, igual in (("letra", "letra original"),
                            ("link do youtube", "link youtube")):
            if dados.get(nome):
                dados[igual] = dados[nome]
        m = {destino: dados.get(origem, "") for origem, destino in campos.items()}
        m["audio"] = link_audio(dados.get("audio") or m["audio"])
        if not id_youtube(m["youtube"]):
            m["youtube"] = procurar_link_youtube(dados) or m["youtube"]
        if m["mes"].isdigit() and 1 <= int(m["mes"]) <= 12:
            m["mes"] = MESES[int(m["mes"]) - 1]
        if m["titulo"]:
            musicas.append(m)
    return musicas


def guardar(nome, dados):
    caminho = os.path.join(PASTA, nome)
    try:
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with open(caminho + ".tmp", "wb") as f:
            f.write(dados)
        os.replace(caminho + ".tmp", caminho)
    except OSError as ex:
        print("Não foi possível guardar:", ex)


def abrir(nome):
    try:
        with open(os.path.join(PASTA, nome), "rb") as f:
            return f.read()
    except OSError:
        return b""


def ler_json(nome, padrao):
    try:
        dados = json.loads(abrir(nome) or "null")
    except ValueError:
        return padrao
    return dados if isinstance(dados, type(padrao)) else padrao


def guardar_json(nome, dados):
    guardar(nome, json.dumps(dados, ensure_ascii=False).encode())


def guardar_extras(extras, m):
    """Guarda letras vindas da internet e traduções automáticas."""
    d = extras.setdefault(chave(m), {})
    if m["letra"] and not m.get("da_planilha"):
        d["letra"] = m["letra"]
    if m.get("auto"):
        d["auto"], d["de"] = m["auto"], m["letra"]
    guardar_json("extras.json", extras)


def preparar(musicas, extras):
    for m in musicas:
        d = extras.get(chave(m), {})
        m["da_planilha"] = bool(m["letra"])
        m["letra"] = m["letra"] or d.get("letra", "")
        if d.get("de") == m["letra"]:
            m["auto"] = d.get("auto", "")
    return musicas


def copia(m):
    """Tudo o que é preciso para rever a música sem internet."""
    campos = ("titulo", "cantor", "ano", "mes", "letra", "traducao",
              "youtube", "audio", "capa", "auto", "inicio")
    return {c: m.get(c, "") for c in campos}


def data_de(m):
    """Ecrã INÍCIO: Março 2024."""
    return " ".join(p for p in (m["mes"], m["ano"]) if p)


def data_curta(m):
    """Ecrã LETRAS: 2024 • Mar."""
    return " • ".join(p for p in (m["ano"], m["mes"][:3]) if p)


def url_capa(m):
    """1º coluna Capa; 2º miniatura do vídeo no YouTube."""
    if m.get("capa", "").startswith("http"):
        return m["capa"]
    video = id_youtube(m.get("youtube", ""))
    return f"https://img.youtube.com/vi/{video}/hqdefault.jpg" if video else ""


def ficheiro_capa(url):
    return os.path.join("capas", hashlib.sha1(url.encode()).hexdigest())


def procurar(musicas, texto):
    q = norm(texto)
    if not q:
        return []
    return [m for m in musicas
            if all(p in norm(f"{m['titulo']} - {m['cantor']}") for p in q.split())]


def sugerir(musicas, texto, maximo=5):
    """Nomes de cantores e músicas parecidos com o que se está a escrever."""
    q = norm(texto)
    if len(q) < 2:
        return []
    nomes = {}
    for m in musicas:
        for nome, tipo in ((m["cantor"], "Cantor"), (m["titulo"], "Música")):
            if nome:
                nomes.setdefault(norm(nome), (nome, tipo))
    certos = [n for n in nomes if q in n]
    certos.sort(key=lambda n: (not n.startswith(q), n))
    # Aceita pequenos erros de escrita
    certos += [n for n in difflib.get_close_matches(q, list(nomes), maximo, 0.6)
               if n not in certos]
    return [nomes[n] for n in certos if n != q][:maximo]


def recentes(musicas):
    """(destaque ou None, restantes), no máximo QUANTAS_NOVAS no total."""
    novas = musicas[::-1]
    destaque = next((m for m in novas if norm(m.get("destaque")) == "sim"), None)
    resto = [m for m in novas if m is not destaque]
    return destaque, resto[:QUANTAS_NOVAS - (1 if destaque else 0)]


# ===================================================================
# INTERNET
# ===================================================================

async def pedir(url, **kw):
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
        metodo = "POST" if "data" in kw else "GET"
        r = await c.request(metodo, url, **kw)
        r.raise_for_status()
        return r


async def letra_online(m):
    """Só é chamada quando a planilha não tem a letra."""
    try:
        r = await pedir("https://lrclib.net/api/get", params={
            "artist_name": m["cantor"], "track_name": m["titulo"]})
        letra = r.json().get("plainLyrics")
        if letra:
            return letra.strip()
    except Exception:
        pass
    try:
        r = await pedir("https://api.lyrics.ovh/v1/"
                        f"{quote(m['cantor'], safe='')}/{quote(m['titulo'], safe='')}")
        return (r.json().get("lyrics") or "").strip()
    except Exception:
        return ""


async def traduzir(texto):
    """Google Translate (endereço gratuito, não oficial)."""
    try:
        r = await pedir("https://translate.googleapis.com/translate_a/single",
                        params={"client": "gtx", "sl": "auto", "tl": "pt", "dt": "t"},
                        data={"q": texto})
        return "".join(p[0] for p in r.json()[0] if p[0]).strip()
    except Exception:
        return ""


async def previa(m):
    """1º áudio autorizado da planilha; 2º prévia oficial do iTunes."""
    if m["audio"]:
        return m["audio"]
    try:
        r = await pedir("https://itunes.apple.com/search", params={
            "term": f"{m['cantor']} {m['titulo']}", "media": "music", "limit": 10})
        for x in r.json().get("results", []):
            # Exige o mesmo título e cantor para não tocar a música de outra pessoa
            if (norm(x.get("trackName")) == norm(m["titulo"])
                    and norm(x.get("artistName")) == norm(m["cantor"])):
                return x.get("previewUrl", "")
    except Exception:
        return None  # sem resposta: tenta de novo mais tarde
    return ""


# ===================================================================
# COMPATIBILIDADE (Flet 0.28.3 e Flet 1.x)
# ===================================================================

NOVO = hasattr(ft, "BoxFit")  # só existe no Flet novo
CENTRO = ft.Alignment(0, 0)


def margem(horizontal=0, vertical=0):
    return ft.Padding(left=horizontal, top=vertical,
                      right=horizontal, bottom=vertical)


def linha_em_baixo(cor, largura=1):
    return ft.Border(bottom=ft.BorderSide(largura, cor))


def acao(funcao, *args):
    """Cria o tratamento de um clique (funciona com funções normais e async)."""
    async def tratar(e):
        resultado = funcao(*args)
        if inspect.isawaitable(resultado):
            await resultado
    return tratar


def abrir_janela(page, janela):
    if NOVO:
        page.show_dialog(janela)
    else:
        page.open(janela)


def fechar_janela(page, janela):
    if NOVO:
        janela.open = False
        janela.update()
    else:
        page.close(janela)


def item_menu(texto, ao_clicar=None):
    extra = {"content": texto} if NOVO else {"text": texto}
    return ft.PopupMenuItem(on_click=ao_clicar, **extra)


def imagem(guardada, url, lado, se_falhar):
    opcoes = {"width": lado, "height": lado, "border_radius": 8,
              "error_content": se_falhar}
    if NOVO:
        return ft.Image(src=guardada or url, fit=ft.BoxFit.COVER, **opcoes)
    if guardada:
        opcoes["src_base64"] = base64.b64encode(guardada).decode()
    else:
        opcoes["src"] = url
    return ft.Image(fit=ft.ImageFit.COVER, **opcoes)


def menu_termux(texto):
    """Abre a lista de partilha do Android a partir do Termux."""
    if shutil.which("termux-share"):
        comando, entrada = ["termux-share", "-a", "send"], texto.encode()
    elif shutil.which("am"):
        comando = ["am", "start", "-a", "android.intent.action.SEND",
                   "-t", "text/plain",
                   "--es", "android.intent.extra.TEXT", texto]
        entrada = None
    else:
        return False
    try:
        return subprocess.run(comando, input=entrada, timeout=15,
                              capture_output=True).returncode == 0
    except (OSError, subprocess.TimeoutExpired) as ex:
        print("Partilha falhou:", ex)
        return False


class Telefone:
    """Partilhar, copiar, abrir links, baixar ficheiros e tocar áudio."""

    def __init__(self, page):
        self.page = page
        self.audio = None
        if NOVO:
            # Criados uma só vez e mantidos enquanto a app estiver aberta
            self.partilha = ft.Share()
            self.copiador = ft.Clipboard()
            self.lancador = ft.UrlLauncher()
            self.seletor = ft.FilePicker()

    async def partilhar(self, texto):
        """Devolve False se só foi possível copiar o texto."""
        try:
            if NOVO:
                await self.partilha.share_text(texto)
                return True
            if await asyncio.to_thread(menu_termux, texto):
                return True
        except Exception as ex:
            print("Partilha falhou:", ex)
        if NOVO:
            await self.copiador.set(texto)
        else:
            self.page.set_clipboard(texto)
        return False

    async def abrir_link(self, url):
        if NOVO:
            await self.lancador.launch_url(
                url, mode=ft.LaunchMode.EXTERNAL_APPLICATION)
        else:
            self.page.launch_url(url)

    async def baixar(self, nome, texto):
        """Devolve a mensagem a mostrar à pessoa."""
        nome = re.sub(r'[\\/:*?"<>|\n]+', " ", nome).strip()[:80] + ".txt"
        dados = texto.encode("utf-8")
        if NOVO:
            # O Android pergunta onde guardar o ficheiro
            try:
                caminho = await self.seletor.save_file(
                    file_name=nome, src_bytes=dados)
            except Exception as ex:
                print("Não foi possível baixar:", ex)
                return "Não foi possível baixar a letra"
            if self.page.web:
                return "Letra baixada"
            return "Letra baixada" if caminho else "Download cancelado"
        for pasta in (os.path.expanduser("~/storage/downloads"),
                      "/storage/emulated/0/Download",
                      os.path.join(PASTA, "baixadas")):
            try:
                if pasta.startswith(PASTA):
                    os.makedirs(pasta, exist_ok=True)
                elif not os.path.isdir(pasta):
                    continue
                caminho = os.path.join(pasta, nome)
                with open(caminho, "wb") as f:
                    f.write(dados)
                return f"Letra baixada: {caminho}"
            except OSError as ex:
                print("Não foi possível baixar:", ex)
        return "Não foi possível baixar a letra"

    async def tocar(self, url):
        self.audio = Audio(src=url, autoplay=True)
        if not NOVO:
            self.page.overlay.append(self.audio)
        self.page.update()

    def parar(self):
        audio, self.audio = self.audio, None
        if audio is None:
            return
        if NOVO:
            self.page.run_task(self._libertar, audio)
            return
        try:
            audio.pause()
            if audio in self.page.overlay:
                self.page.overlay.remove(audio)
            self.page.update()
        except Exception as ex:
            print("Áudio:", ex)

    async def _libertar(self, audio):
        try:
            await audio.release()
        except Exception as ex:
            print("Áudio:", ex)


# ===================================================================
# JANELINHA DO YOUTUBE (precisa do flet-webview; só no APK)
# ===================================================================

PAGINA_PLAYER = """<!DOCTYPE html>
<html><head>
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="strict-origin-when-cross-origin">
<style>html,body,#player{margin:0;width:100%;height:100%;background:#000;overflow:hidden}</style>
</head><body>
<div id="player"></div>
<script src="https://www.youtube.com/iframe_api"></script>
<script>
var INICIO = __INICIO__, DURACAO = __DURACAO__;
var player, visto = 0, acabou = false;
function fim() {
  if (!acabou) { acabou = true; console.log("LMB:fim"); }
}
function onYouTubeIframeAPIReady() {
  player = new YT.Player("player", {
    width: "100%", height: "100%", videoId: "__VIDEO__",
    playerVars: {autoplay: 1, playsinline: 1, start: INICIO,
                 end: INICIO + DURACAO, origin: "__ORIGEM__"},
    events: {
      onStateChange: function (e) { if (e.data === 0) fim(); },
      onError: function (e) { console.log("LMB:erro:" + e.data); }
    }
  });
  // Conta só o tempo em que o vídeo está mesmo a tocar
  setInterval(function () {
    if (!player.getPlayerState || player.getPlayerState() !== 1) return;
    if (player.getCurrentTime() < INICIO - 1) return;
    visto += 0.5;
    if (visto >= DURACAO || player.getCurrentTime() >= INICIO + DURACAO) fim();
  }, 500);
}
</script>
</body></html>"""


def pagina_player(video, inicio):
    pagina = PAGINA_PLAYER
    for marca, valor in (("__VIDEO__", video), ("__INICIO__", inicio),
                         ("__DURACAO__", DURACAO_PREVIA),
                         ("__ORIGEM__", f"https://{ID_APP}")):
        pagina = pagina.replace(marca, str(valor))
    return pagina


async def chamar(funcao, *args, **kw):
    """Os métodos do WebView são async no Flet novo e normais no antigo."""
    resultado = funcao(*args, **kw)
    if inspect.isawaitable(resultado):
        await resultado


class Janelinha:
    """Player oficial do YouTube a flutuar por cima da aplicação."""

    BARRA, BORDA = 36, 6

    def __init__(self, page, avisar):
        self.page = page
        self.avisar = avisar
        self.caixa = self.web = None
        self.grande = False
        self.direita, self.fundo = 6, JANELA_FUNDO  # onde a pessoa a deixou
        self.arrasto = None

    def disponivel(self):
        sistema = str(self.page.platform).lower()
        return (fwv is not None and not self.page.web
                and sistema.endswith(("android", "ios", "macos")))

    async def abrir(self, video, inicio):
        await self.fechar()
        try:
            web = fwv.WebView(url="about:blank", expand=True)
            web.on_console_message = lambda e: self.page.run_task(
                self.mensagem, web, getattr(e, "message", None) or e.data)
            self._montar(web)
            await asyncio.sleep(0.5)  # o WebView precisa de aparecer primeiro
            if self.web is not web:
                return  # entretanto a pessoa fechou
            await chamar(web.load_html, pagina_player(video, inicio),
                         base_url=f"https://{ID_APP}")
        except Exception as ex:
            print("Janelinha:", ex)
            await self.fechar()
            self.avisar(PREVIA_FALHOU)
            return
        self.page.run_task(self.limite, web)

    def _montar(self, web):
        def botao(icone, dica, funcao):
            return ft.IconButton(
                icon=icone, tooltip=dica, icon_color="#FFFFFF", icon_size=20,
                width=self.BARRA, height=self.BARRA, padding=0,
                on_click=acao(funcao))

        self.web, self.grande = web, False
        self.botao_tamanho = botao(ft.Icons.OPEN_IN_FULL, "Expandir",
                                   self.expandir)
        # Arrasta-se pela barra: o dedo sobre o vídeo fica para o YouTube
        pega = ft.GestureDetector(
            content=ft.Container(
                ft.Icon(ft.Icons.DRAG_HANDLE, color="#FFFFFF", size=22),
                height=self.BARRA, alignment=CENTRO, bgcolor="#000000"),
            drag_interval=30, expand=True,
            on_pan_start=self.pegar, on_pan_update=self.arrastar)
        self.barra = ft.Row(
            [pega, self.botao_tamanho,
             botao(ft.Icons.CLOSE, "Parar", self.fechar)],
            spacing=4, height=self.BARRA)
        # Os botões ficam acima do vídeo: nada pode tapar o player
        self.moldura = ft.Container(web)
        self.caixa = ft.Container(
            ft.Column([self.barra, self.moldura], spacing=0, tight=True),
            bgcolor="#000000", border_radius=12,
            padding=ft.Padding(left=self.BORDA, top=0,
                               right=self.BORDA, bottom=self.BORDA),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            shadow=ft.BoxShadow(blur_radius=18, color="#80000000"))
        self._medir()
        self.page.overlay.append(self.caixa)
        self.page.update()

    def _medir(self):
        """Muda só o tamanho: o WebView é o mesmo, o vídeo não recomeça."""
        largura = (self.page.width or 360) if self.grande else JANELA_LARGURA
        video = largura - 2 * self.BORDA
        altura = (max(VIDEO_ALTURA, round(video * 9 / 16))
                  if self.grande else VIDEO_ALTURA)
        self.moldura.width, self.moldura.height = video, altura
        self.barra.width = video
        self.caixa.width = largura
        self.caixa.height = self.BARRA + altura + self.BORDA
        self._colocar()

    def _colocar(self):
        """Põe a janela no sítio escolhido, sem a deixar sair do ecrã."""
        max_direita = max(0, (self.page.width or 360) - self.caixa.width)
        max_fundo = max(0, (self.page.height or 700) - self.caixa.height - 40)
        self.direita = min(max(self.direita, 0), max_direita)
        self.fundo = min(max(self.fundo, 0), max_fundo)
        self.caixa.right, self.caixa.bottom = self.direita, self.fundo

    def pegar(self, e):
        dedo = e.global_position
        self.arrasto = (dedo.x, dedo.y, self.direita, self.fundo)

    def arrastar(self, e):
        if self.caixa is None or self.arrasto is None:
            return
        x, y, direita, fundo = self.arrasto
        dedo = e.global_position
        # right e bottom crescem no sentido contrário ao do dedo
        self.direita = direita - (dedo.x - x)
        self.fundo = fundo - (dedo.y - y)
        self._colocar()
        self.caixa.update()

    def expandir(self):
        if self.caixa is None:
            return
        self.grande = not self.grande
        self.botao_tamanho.icon = (ft.Icons.CLOSE_FULLSCREEN if self.grande
                                   else ft.Icons.OPEN_IN_FULL)
        self._medir()
        self.page.update()

    async def fechar(self):
        caixa, web = self.caixa, self.web
        self.caixa = self.web = None
        if caixa is None:
            return
        try:  # sai da página do YouTube para o som parar de imediato
            await chamar(web.load_request, "about:blank")
        except Exception as ex:
            print("Janelinha:", ex)
        if caixa in self.page.overlay:
            self.page.overlay.remove(caixa)
        self.page.update()

    async def mensagem(self, web, texto):
        """Recados da página do player."""
        if web is not self.web:
            return
        texto = str(texto)
        if "LMB:fim" in texto:
            await self.fechar()
        elif "LMB:erro" in texto:
            print("Player do YouTube:", texto)
            await self.fechar()
            # 101, 150 e 153: o dono do vídeo ou o YouTube recusam o player
            codigo = texto.rsplit(":", 1)[-1].strip()
            bloqueado = codigo in ("101", "150")
            aviso = PREVIA_BLOQUEADA if bloqueado else PREVIA_FALHOU
            self.avisar(f"{aviso} (erro {codigo})")

    async def limite(self, web):
        """Segurança: se o player nunca responder, a janela não fica presa."""
        await asyncio.sleep(120)
        if web is self.web:
            await self.fechar()


# ===================================================================
# APLICAÇÃO
# ===================================================================

class App:
    def __init__(self, page):
        self.page = page
        self.telefone = Telefone(page)
        self.janelinha = Janelinha(page, self.avisar)

        self.prefs = ler_json("preferencias.json", {})
        self.extras = ler_json("extras.json", {})
        self.guardadas = ler_json("guardadas.json", [])
        self.previas = {}  # prévias já verificadas no iTunes
        self.cor = {}      # cores do tema em uso

        self.musicas = []
        self.atual = None
        self.aba = "inicio"
        self.versao = self.prefs.get("abrir", "original")
        self.ver_guardadas = False
        self.offline = False
        self.erro = ""
        self.carregado = False
        self.lista = None  # lista do INÍCIO (nova em cada entrada)

        self.faixa = None  # mensagem visível no topo
        self.vez = 0    # número da actualização em curso
        self.toque = 0  # número do último toque em TOCAR
        self.puxar = {"total": 0, "hora": 0, "ocupado": False}

    # ---------- arranque e ecrã fixo ----------

    def iniciar(self):
        """Mostra logo o ecrã completo; a internet só vem depois."""
        page = self.page
        page.title = "LMB"
        page.padding = 12
        page.theme = ft.Theme(color_scheme_seed=VERDE)
        page.dark_theme = ft.Theme(color_scheme_seed=VERDE)

        self.pesquisa = ft.TextField(
            hint_text="Pesquisa uma música...", expand=True, height=46,
            border_radius=24, content_padding=10, prefix_icon=ft.Icons.SEARCH,
            on_change=acao(self.pesquisar))
        self.menu = ft.PopupMenuButton(icon=ft.Icons.MORE_VERT, items=[
            item_menu("Partilhar", acao(self.partilhar_app)),
            item_menu("Preferências", acao(self.abrir_preferencias)),
            item_menu(f"Versão {VERSAO}"),
        ])
        self.roda_anel = ft.ProgressRing(width=22, height=22, stroke_width=3)
        self.roda = ft.Row([self.roda_anel], visible=False,
                           alignment=ft.MainAxisAlignment.CENTER)
        self.sem_net = ft.Container(
            ft.Text("Sem internet", size=12, color="#7A4B00"),
            bgcolor="#FFF1D6", border_radius=8, padding=6,
            alignment=CENTRO, visible=False)
        self.abas = ft.Row()
        self.corpo = ft.Container(expand=True)

        # O que já está no telefone
        try:
            self.musicas = preparar(
                ler_csv(abrir("musicas.csv").decode("utf-8-sig")), self.extras)
        except Exception:
            self.musicas = []

        self.aplicar_tema()
        page.add(ft.SafeArea(ft.Column([
            ft.Row([self.pesquisa, self.menu], spacing=4),
            self.sem_net,
            self.roda,
            self.abas,
            self.corpo,
        ], expand=True), expand=True))
        self.desenhar()

        page.on_platform_brightness_change = acao(self.mudou_tema_do_telefone)
        if NOVO:  # botão "voltar" do Android
            page.views[0].can_pop = False
            page.views[0].on_confirm_pop = acao(self.voltar_android)

        # Fora do ecrã o vídeo não pode continuar só com som
        page.on_app_lifecycle_state_change = self.mudou_estado

        page.run_task(self.atualizar)
        page.run_task(self.vigiar_rede)

    def avisar(self, mensagem):
        """Faixa no topo do ecrã; desaparece sozinha."""
        self.esconder_aviso(self.faixa)
        bom = mensagem.startswith(AVISOS_BONS)
        self.faixa = ft.Container(
            ft.Text(mensagem, size=15, color="#FFFFFF",
                    weight=ft.FontWeight.BOLD,
                    text_align=ft.TextAlign.CENTER),
            top=45, left=12, right=12, padding=14, border_radius=10,
            bgcolor=VERDE if bom else VERMELHO, alignment=CENTRO,
            shadow=ft.BoxShadow(blur_radius=14, color="#66000000"))
        self.page.overlay.append(self.faixa)
        self.page.update()
        self.page.run_task(self.apagar_aviso, self.faixa)

    def esconder_aviso(self, faixa):
        if faixa is not None and faixa in self.page.overlay:
            self.page.overlay.remove(faixa)
            self.page.update()

    async def apagar_aviso(self, faixa):
        await asyncio.sleep(4)
        self.esconder_aviso(faixa)

    # ---------- tema ----------

    def escuro(self):
        tema = self.prefs.get("tema", "claro")
        if tema == "auto":
            brilho = str(self.page.platform_brightness).lower()
            return brilho.endswith("dark")
        return tema == "escuro"

    def aplicar_tema(self):
        tema = self.prefs.get("tema", "claro")
        self.page.theme_mode = {"escuro": ft.ThemeMode.DARK,
                                "auto": ft.ThemeMode.SYSTEM
                                }.get(tema, ft.ThemeMode.LIGHT)
        cor = self.cor
        cor.update(TEMAS["escuro" if self.escuro() else "claro"])
        self.page.bgcolor = cor["fundo"]
        self.pesquisa.color = cor["texto"]
        self.pesquisa.bgcolor = self.pesquisa.border_color = cor["suave"]
        self.menu.icon_color = self.roda_anel.color = cor["texto"]
        self.menu.bgcolor = cor["fundo"]

    def mudou_tema_do_telefone(self):
        if self.prefs.get("tema") == "auto":
            self.aplicar_tema()
            self.desenhar()

    # ---------- peças reutilizadas (cada chamada cria peças novas) ----------

    def texto(self, valor, tamanho=14, cor="texto", negrito=False, **kw):
        return ft.Text(valor, size=tamanho, color=self.cor.get(cor, cor),
                       weight=ft.FontWeight.BOLD if negrito else None, **kw)

    def botao(self, texto, ao_clicar, fundo, cor, borda=None, icone=None,
              expand=1, altura=38, letra=11):
        partes = [ft.Icon(icone, size=14, color=cor)] if icone else []
        partes.append(ft.Text(texto, size=letra, color=cor, no_wrap=True,
                              weight=ft.FontWeight.BOLD))
        lado = ft.BorderSide(1.5, borda) if borda else None
        return ft.Container(
            ft.Row(partes, spacing=2, tight=True,
                   alignment=ft.MainAxisAlignment.CENTER),
            on_click=ao_clicar, expand=expand, height=altura, bgcolor=fundo,
            border=ft.Border(top=lado, right=lado, bottom=lado, left=lado)
            if lado else None,
            border_radius=8, alignment=CENTRO, ink=True,
            padding=margem(horizontal=2 if expand else 12))

    def botao_tocar(self, m, **kw):
        return self.botao("TOCAR", acao(self.tocar, m), VERDE, "#FFFFFF", **kw)

    def botao_youtube(self, m, **kw):
        return self.botao("VER NO YOUTUBE", acao(self.youtube, m),
                          self.cor["fundo"], VERMELHO, VERMELHO, **kw)

    def botoes_cartao(self, m):
        return ft.Row([
            self.botao_tocar(m, icone=ft.Icons.PLAY_ARROW, expand=8),
            self.botao("VER LETRA", acao(self.abrir_letra, m),
                       self.cor["forte"], self.cor["sobre_forte"], expand=8),
            self.botao_youtube(m, icone=ft.Icons.SMART_DISPLAY, expand=13),
        ], spacing=5)

    def capa(self, m, lado=72):
        def vazia():
            return ft.Container(
                ft.Icon(ft.Icons.MUSIC_NOTE, color="#FFFFFF", size=32),
                width=lado, height=lado, border_radius=8, bgcolor="#1C1C1C",
                alignment=CENTRO)

        url = url_capa(m)
        if not url:
            return vazia()
        guardada = abrir(ficheiro_capa(url))
        if not guardada and "hqdefault" in url:  # capa da versão anterior
            guardada = abrir(ficheiro_capa(url.replace("hqdefault", "mqdefault")))
        return imagem(guardada, url, lado, vazia())

    def cartao(self, m):
        return ft.Container(
            padding=margem(vertical=14),
            border=linha_em_baixo(self.cor["linha"]),
            content=ft.Row([
                self.capa(m),
                ft.Column([
                    ft.Row([
                        self.texto(m["titulo"], 18, negrito=True, expand=True),
                        self.texto(data_de(m), 12, "cinza"),
                    ], vertical_alignment=ft.CrossAxisAlignment.START),
                    self.texto(m["cantor"], 14, "cinza"),
                    self.botoes_cartao(m),
                ], expand=True, spacing=4),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.START))

    def cartao_destaque(self, m):
        return ft.Container(
            padding=12, border_radius=14, bgcolor=self.cor["cartao"],
            content=ft.Column([
                self.texto("Destaque", 12, VERDE, negrito=True),
                ft.Row([
                    self.capa(m, 110),
                    ft.Column([
                        self.texto(m["titulo"], 22, negrito=True),
                        self.texto(m["cantor"], 15, "cinza"),
                        self.texto(data_de(m), 12, "cinza"),
                    ], expand=True, spacing=4),
                ], spacing=12),
                self.botoes_cartao(m),
            ], spacing=8))

    def linha_guardada(self, m):
        return ft.Container(
            border=linha_em_baixo(self.cor["linha"]),
            padding=margem(vertical=8),
            content=ft.Row([
                self.capa(m),
                ft.Container(ft.Column([
                    self.texto(m["titulo"], 16, negrito=True),
                    self.texto(m["cantor"], 13, "cinza"),
                ], spacing=2), expand=True,
                    on_click=acao(self.abrir_guardada, m)),
                ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, tooltip="Apagar",
                              icon_color=self.cor["cinza"],
                              on_click=acao(self.apagar, m)),
            ], spacing=12))

    # ---------- navegação ----------

    def desenhar(self):
        """Reconstrói as abas e o ecrã actual sempre com controlos novos."""
        self.abas.controls = [self.criar_aba("INÍCIO", "inicio"),
                              self.criar_aba("LETRAS", "letras")]
        if self.aba == "inicio":
            opcoes = {"scroll_interval" if NOVO else "on_scroll_interval": 0}
            self.lista = ft.ListView(expand=True, spacing=10,
                                     on_scroll=self.ao_deslizar, **opcoes)
            self.encher_inicio()
            self.corpo.content = self.lista
        else:
            self.lista = None
            self.corpo.content = self.ecra_letras()
        self.page.update()

    def criar_aba(self, titulo, nome):
        activa = self.aba == nome
        return ft.Container(
            self.texto(titulo, 16, "texto" if activa else "cinza", negrito=True),
            border=linha_em_baixo(
                self.cor["texto" if activa else "fundo"], 3),
            height=42, expand=True, alignment=CENTRO,
            on_click=acao(self.mudar_aba, nome))

    def mudar_aba(self, nova):
        self.parar()
        if nova == "inicio":
            self.pesquisa.value = ""
        elif not self.atual and self.musicas:
            # Sem internet e com letras guardadas, mostra primeiro a lista delas
            if not (self.offline and self.guardadas):
                self.atual = self.musicas[-1]  # a mais nova
        self.aba, self.ver_guardadas = nova, False
        self.desenhar()

    def abrir_letra(self, m):
        self.parar()
        self.atual, self.aba, self.ver_guardadas = m, "letras", False
        self.versao = self.prefs.get("abrir", "original")
        self.desenhar()

    async def voltar_android(self):
        sair = self.aba == "inicio" and not self.pesquisa.value
        if not sair:
            self.mudar_aba("inicio")
        await self.page.views[0].confirm_pop(sair)

    # ---------- ecrã INÍCIO ----------

    def encher_inicio(self):
        q = norm(self.pesquisa.value)
        # Sem internet, a pesquisa também encontra as letras guardadas
        todas = list(self.musicas)
        conhecidas = {chave(m) for m in todas}
        so_guardadas = [dict(g) for g in self.guardadas
                        if chave(g) not in conhecidas]
        itens = []
        if q:
            todas += so_guardadas
            achadas = procurar(todas, q)
            itens += [self.linha_sugestao(*s) for s in sugerir(todas, q)]
            itens += [self.cartao(m) for m in achadas]
            if not achadas:
                itens += [
                    self.texto("Não está na nossa lista. Para procurar a letra "
                               "na internet, escreve: Título - Cantor",
                               cor="cinza"),
                    ft.Row([self.botao(
                        "Procurar letra na internet", acao(self.procurar_fora),
                        self.cor["suave"], self.cor["texto"], expand=None,
                        letra=13)])]
        else:
            if self.offline and self.guardadas:
                itens.append(self.texto("Letras guardadas no telefone", 16,
                                        negrito=True))
                itens += [self.linha_guardada(m) for m in self.guardadas]
            destaque, resto = recentes(self.musicas)
            if destaque:
                itens.append(self.cartao_destaque(destaque))
            itens += [self.cartao(m) for m in resto]
            if not self.musicas:
                itens.append(self.texto(self.mensagem_vazia(), cor="cinza"))
        # Com poucas músicas a lista tem de "sobrar" para se poder puxar
        falta = (self.page.height or 800) - 130 - 130 * len(itens)
        if falta > 0:
            itens.append(ft.Container(height=falta + 20))
        self.lista.controls = itens

    def mensagem_vazia(self):
        if self.offline:
            return ("Sem internet. As músicas aparecem sozinhas quando a "
                    "ligação voltar.")
        if self.erro:
            return self.erro
        return "Ainda não há músicas." if self.carregado else "A carregar as músicas..."

    def actualizar_inicio(self):
        """Actualiza a lista sem perder o sítio onde a pessoa está."""
        if self.aba == "inicio" and self.lista is not None:
            self.encher_inicio()
            self.page.update()

    def linha_sugestao(self, nome, tipo):
        return ft.ListTile(
            leading=ft.Icon(ft.Icons.PERSON if tipo == "Cantor"
                            else ft.Icons.MUSIC_NOTE, color=self.cor["cinza"]),
            title=self.texto(nome), subtitle=self.texto(tipo, 12, "cinza"),
            dense=True, on_click=acao(self.escolher_sugestao, nome))

    def escolher_sugestao(self, nome):
        self.pesquisa.value = nome
        self.actualizar_inicio()

    def pesquisar(self):
        if self.aba == "inicio":
            self.actualizar_inicio()
        else:
            self.aba = "inicio"
            self.desenhar()

    def procurar_fora(self):
        partes = [p.strip() for p in self.pesquisa.value.split("-", 1)]
        if len(partes) != 2 or not all(partes):
            self.avisar("Escreve assim: Título - Cantor")
            return
        self.abrir_letra({"titulo": partes[0], "cantor": partes[1], "ano": "",
                          "mes": "", "letra": "", "traducao": "",
                          "youtube": "", "audio": ""})

    # ---------- ecrã LETRAS ----------

    def ecra_letras(self):
        cor = self.cor
        vendo = self.ver_guardadas or not self.atual
        topo = []
        if self.atual:
            topo.append(ft.Row([self.botao(
                "Voltar à letra" if vendo else "Guardadas",
                acao(self.alternar_vista), cor["suave"], cor["texto"],
                expand=None, altura=32,
                icone=ft.Icons.ARROW_BACK if vendo else ft.Icons.BOOKMARKS)],
                alignment=ft.MainAxisAlignment.END))
        else:
            topo.append(self.texto("Letras guardadas", 18))

        if vendo:
            itens = [self.linha_guardada(m) for m in self.guardadas] or [
                self.texto("Abre uma letra e toca em Guardar.", 13, "cinza")]
            conteudo = [ft.ListView(itens, expand=True, spacing=6)]
        else:
            conteudo = self.letra_aberta(self.atual)
        return ft.Column(topo + conteudo, expand=True, spacing=8)

    def alternar_vista(self):
        self.ver_guardadas = not self.ver_guardadas
        self.desenhar()

    def letra_aberta(self, m):
        cor = self.cor
        area = ft.Text(A_CARREGAR, size=self.prefs.get("letra", 21),
                       color=cor["texto"], selectable=True)
        nota = ft.Text("", size=13, color=cor["cinza"], italic=True)

        def opcao(titulo, versao):
            activa = self.versao == versao
            return self.botao(titulo, acao(self.escolher_versao, versao),
                              cor["texto" if activa else "suave"],
                              cor["fundo" if activa else "texto"], altura=32)

        def contorno(titulo, ao_clicar, icone, tom=None):
            tom = tom or cor["texto"]
            return self.botao(titulo, ao_clicar, cor["fundo"], tom, tom,
                              altura=32, icone=icone)

        guardada = self.esta_guardada(m)
        controlos = [
            ft.Row([
                self.texto(m["titulo"], 28, negrito=True, expand=True),
                self.texto(data_curta(m), 13, "cinza"),
            ]),
            self.texto(m["cantor"], 18, negrito=True),
            ft.Row([opcao("Original", "original"),
                    opcao("Tradução", "traducao")], spacing=8),
            ft.Row([
                contorno("Guardada" if guardada else "Guardar",
                         acao(self.alternar_guardada, m),
                         ft.Icons.BOOKMARK if guardada
                         else ft.Icons.BOOKMARK_BORDER),
                contorno("Baixar", acao(self.baixar, m, area),
                         ft.Icons.DOWNLOAD),
                contorno("Partilhar", acao(self.partilhar_letra, m, area),
                         ft.Icons.SHARE, VERDE),
            ], spacing=8),
            ft.Column([area, nota], expand=True, scroll=ft.ScrollMode.AUTO),
            ft.Row([self.botao_tocar(m, altura=52, letra=14),
                    self.botao_youtube(m, altura=52, letra=14)], spacing=12),
        ]
        self.page.run_task(self.mostrar_texto, m, area, nota)
        return controlos

    def escolher_versao(self, versao):
        self.versao = versao
        self.desenhar()

    async def mostrar_texto(self, m, area, nota):
        versao = self.versao

        def antigo():
            return self.atual is not m or self.versao != versao

        # Planilha primeiro; internet só se a célula estiver vazia
        if not m["letra"]:
            m["letra"] = await letra_online(m)
            if m["letra"]:
                guardar_extras(self.extras, m)
        if antigo():
            return
        texto, aviso = m["letra"] or SEM_LETRA, ""
        if versao == "traducao":
            if m["traducao"]:
                texto = m["traducao"]
            elif m["letra"]:
                auto = m.get("auto") or await traduzir(m["letra"])
                if antigo():
                    return
                if auto:
                    m["auto"] = auto
                    guardar_extras(self.extras, m)
                    texto, aviso = auto, "Tradução automática"
                else:
                    aviso = "Tradução indisponível: a mostrar a letra original"
        area.value, nota.value = texto, aviso
        self.page.update()

    def texto_pronto(self, area):
        if area.value in (None, "", A_CARREGAR, SEM_LETRA):
            self.avisar(SEM_LETRA)
            return ""
        return area.value

    async def baixar(self, m, area):
        texto = self.texto_pronto(area)
        if not texto:
            return
        nome = f"{m['titulo']} - {m['cantor']}"
        if self.versao == "traducao":
            nome += " (tradução)"
        self.avisar(await self.telefone.baixar(
            nome, f"{m['titulo']}\n{m['cantor']}\n\n{texto}\n"))

    async def partilhar_letra(self, m, area):
        texto = self.texto_pronto(area)
        if not texto:
            return
        mensagem = f"*{m['titulo']}* - {m['cantor']}\n\n{texto}"
        if not await self.telefone.partilhar(mensagem):
            self.avisar("Letra copiada: cola onde quiseres enviar")

    async def partilhar_app(self):
        texto = ("Ouve os nossos cantores e vê as letras das músicas! "
                 + LINK_APP).strip()
        if not await self.telefone.partilhar(texto):
            self.avisar("Convite copiado: cola onde quiseres enviar")

    # ---------- letras guardadas ----------

    def esta_guardada(self, m):
        return any(chave(g) == chave(m) for g in self.guardadas)

    def remover_guardada(self, m):
        self.guardadas = [g for g in self.guardadas if chave(g) != chave(m)]
        guardar_json("guardadas.json", self.guardadas)

    def alternar_guardada(self, m):
        if self.esta_guardada(m):
            self.remover_guardada(m)
            self.avisar("Letra removida")
        elif not m["letra"]:
            self.avisar(SEM_LETRA)
            return
        else:
            self.guardadas.insert(0, copia(m))
            guardar_json("guardadas.json", self.guardadas)
            self.page.run_task(self.completar_guardada, m)
            self.avisar("Letra guardada")
        self.desenhar()

    async def completar_guardada(self, m):
        """Guarda também a tradução, para a poder ler sem internet."""
        if m["traducao"] or m.get("auto"):
            return
        auto = await traduzir(m["letra"])
        if not auto:
            return
        m["auto"] = auto
        guardar_extras(self.extras, m)
        for g in self.guardadas:
            if chave(g) == chave(m):
                g["auto"] = auto
        guardar_json("guardadas.json", self.guardadas)

    def abrir_guardada(self, m):
        # Se ainda está na planilha, usa a versão mais recente
        atual = next((x for x in self.musicas if chave(x) == chave(m)), None)
        self.abrir_letra(atual if atual and atual["letra"] else dict(m))

    def apagar(self, m):
        def sim():
            fechar_janela(self.page, janela)
            self.remover_guardada(m)
            self.desenhar()

        janela = ft.AlertDialog(
            title=ft.Text("Apagar esta letra guardada?", size=17),
            actions=[
                ft.TextButton("Cancelar", on_click=acao(
                    lambda: fechar_janela(self.page, janela))),
                ft.TextButton("Apagar", on_click=acao(sim)),
            ])
        abrir_janela(self.page, janela)

    # ---------- preferências ----------

    def abrir_preferencias(self):
        corpo = ft.Container(width=280)

        def grupo(titulo, nome, padrao, opcoes):
            escolhido = self.prefs.get(nome, padrao)
            botoes = []
            for valor, rotulo in opcoes:
                activo = valor == escolhido
                botoes.append(self.botao(
                    rotulo, acao(mudar, nome, valor),
                    VERDE if activo else self.cor["suave"],
                    "#FFFFFF" if activo else self.cor["texto"],
                    altura=36, letra=12))
            return ft.Column([self.texto(titulo, 13, "cinza"),
                              ft.Row(botoes, spacing=6)],
                             tight=True, spacing=6)

        def pintar():
            janela.bgcolor = self.cor["fundo"]
            titulo.color = self.cor["texto"]
            corpo.content = ft.Column([
                grupo("Tema", "tema", "claro",
                      [("claro", "Claro"), ("escuro", "Escuro"),
                       ("auto", "Automático")]),
                grupo("Abrir a letra em", "abrir", "original",
                      [("original", "Original"), ("traducao", "Tradução")]),
                grupo("Tamanho da letra", "letra", 21,
                      [(17, "Pequena"), (21, "Normal"), (26, "Grande")]),
            ], tight=True, spacing=16)

        def mudar(nome, valor):
            self.prefs[nome] = valor
            guardar_json("preferencias.json", self.prefs)
            if nome == "abrir":
                self.versao = valor
            self.aplicar_tema()
            pintar()
            self.desenhar()  # o ecrã por trás muda na hora

        titulo = ft.Text("Preferências", size=18, weight=ft.FontWeight.BOLD)
        janela = ft.AlertDialog(
            title=titulo, content=corpo,
            shape=ft.RoundedRectangleBorder(radius=16),
            actions=[ft.TextButton("Fechar", on_click=acao(
                lambda: fechar_janela(self.page, janela)))])
        pintar()
        abrir_janela(self.page, janela)

    # ---------- tocar e YouTube ----------

    def parar(self):
        self.toque += 1
        self.telefone.parar()

    async def mudou_estado(self, e):
        if str(e.state).lower().endswith(("hide", "pause")):
            await self.janelinha.fechar()

    async def tocar(self, m):
        self.parar()
        meu = self.toque
        await self.janelinha.fechar()
        if meu != self.toque:
            return
        video = id_youtube(m.get("youtube", ""))
        if not video:
            self.avisar(SEM_PREVIA)
            return
        if self.offline:
            self.avisar("TOCAR precisa de internet")
            return
        if not self.janelinha.disponivel():
            self.avisar(PREVIA_SO_APK)
            return
        await self.janelinha.abrir(video, segundo_inicial(m.get("inicio")))

    async def youtube(self, m):
        if m["youtube"].startswith("http"):
            self.parar()
            await self.janelinha.fechar()
            await self.telefone.abrir_link(m["youtube"])
        else:
            self.avisar("Link do YouTube ainda não disponível")

    # ---------- internet ----------

    def marcar_rede(self, offline):
        mudou = self.offline != offline
        self.offline = self.sem_net.visible = offline
        # Não redesenha uma letra aberta, para não interromper a leitura
        if mudou:
            self.actualizar_inicio()
        self.page.update()

    async def atualizar(self):
        self.vez += 1
        vez = self.vez
        try:
            dados = (await pedir(PLANILHA_CSV)).content
            musicas = ler_csv(dados.decode("utf-8-sig"))
        except Exception as ex:
            # Sem internet não é erro: continua com o que está guardado
            print("Planilha não actualizada:", ex)
            self.carregado = True
            sem_ligacao = isinstance(ex, httpx.TransportError)
            self.erro = "" if sem_ligacao else f"Erro na planilha: {type(ex).__name__}"
            self.marcar_rede(sem_ligacao)
            self.actualizar_inicio()
            return
        self.carregado, self.erro = True, ""
        guardar("musicas.csv", dados)
        self.musicas = preparar(musicas, self.extras)
        self.marcar_rede(False)
        self.actualizar_inicio()
        self.page.run_task(self.baixar_tudo, vez)

    async def baixar_tudo(self, vez):
        """Guarda letras e capas para ver sem internet."""
        for m in list(self.musicas):
            if vez != self.vez or self.offline:
                return
            url = url_capa(m)
            if url and not abrir(ficheiro_capa(url)):
                try:
                    r = await pedir(url)
                    if r.headers.get("content-type", "").startswith("image"):
                        guardar(ficheiro_capa(url), r.content)
                except Exception as ex:
                    print("Capa não baixada:", m["titulo"], ex)
            if not m["letra"]:
                m["letra"] = await letra_online(m)
                if m["letra"]:
                    guardar_extras(self.extras, m)
        if vez == self.vez:
            self.actualizar_inicio()

    async def vigiar_rede(self):
        """Pedido muito pequeno, só para saber se há internet."""
        while True:
            await asyncio.sleep(15)
            try:
                await pedir("https://www.google.com/generate_204")
            except httpx.TransportError:
                self.marcar_rede(True)
                continue
            except Exception:
                pass
            if self.offline:
                await self.atualizar()

    async def ao_deslizar(self, e):
        """Puxar para baixo no topo da lista = actualizar."""
        puxar = self.puxar
        excesso = getattr(e, "overscroll", None)
        if puxar["ocupado"] or not excesso or excesso > 0:
            return
        agora = time.monotonic()
        if agora - puxar["hora"] > 0.5:  # é um gesto novo
            puxar["total"] = 0
        puxar["hora"] = agora
        puxar["total"] += excesso
        if puxar["total"] > -40:
            return
        puxar.update(total=0, ocupado=True)
        self.roda.visible = True
        self.page.update()
        try:
            await self.atualizar()
        finally:
            puxar["ocupado"] = self.roda.visible = False
            self.page.update()


def main(page: ft.Page):
    App(page).iniciar()


# No Termux abre no navegador; no APK abre como aplicação.
NO_TERMUX = "com.termux" in os.getenv("PREFIX", "")
OPCOES = ({"view": ft.AppView.WEB_BROWSER, "port": 8550} if NO_TERMUX else {})

if NOVO:
    ft.run(main, **OPCOES)
else:
    ft.app(target=main, **OPCOES)
