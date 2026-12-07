# AURA2 Corp — AURA Corporativo (Grupo CPA)

Assistente executivo minimalista desenvolvido em **Python (FastAPI) + Interface Web sóbria** para o **Grupo CPA** — projetado para reuniões presenciais, online ou híbridas, organização de processos/qualidade e comandos naturais por voz e texto.

## Recursos principais
* **Escudo de Privacidade LGPD (`PrivacyShield`):** mascara automaticamente **CPF, CNPJ, e-mails, telefones, cartões, chaves de API e termos confidenciais personalizados** antes de enviar contexto à IA e restaura localmente na resposta. Inclui trava **`100% Local`** por reunião.
* **5 Lentes Especializadas de Análise:**
  * *Soluções Digitais & Negócios*
  * *Qualidade & Processos CPA* (fluxogramas reais, gargalos, setores e responsabilidades)
  * *Executiva & Diretoria* · *Comercial & Clientes* · *Geral*
* **Agenda Integrada & Comandos Naturais por Voz/Texto (`Alt + A`):**
  * Fale ou digite naturalmente (ex.: *"tenho dentista essa semana, ainda não marquei; comprar presente terça de tarde"*) e a AURA cria automaticamente **agendamentos, lembretes e prazos** na Agenda;
  * Mini-calendário mensal, botão **`Abrir sala`** nas reuniões agendadas e lembrete discreto no topo.
* **Memória entre Reuniões & Anexos de Contexto:**
  * Consulta automaticamente pendências abertas e decisões de reuniões anteriores (respeitando `100% Local`);
  * Aceita anexar **PDF, planilhas `.xlsx`/`.csv`, `.md` e `.txt`** na pauta para cruzar dados durante a reunião.
* **Ata Rápida (~4s) & Entregáveis em 1 Clique:**
  * **Ata Executiva** editável inline, exportável em **`.md`** (pasta local/SharePoint) e **PDF limpo**;
  * **Fluxograma Visual de Processo (Mermaid SVG baixável)**, **Matriz RACI** e **Follow-up pronto (WhatsApp & E-mail)**.
* **Captação Completa & Celular na Sala (QR Code Offline):**
  * Microfone (seletor de dispositivo + teste de volume), Áudio do PC/Aba, Mic + PC ou Upload de áudio;
  * Servidor dual **HTTP (PC)** + **HTTPS local (Celular via QR Code no Wi-Fi)**.
* **Multi-Provedor de IA:**
  * **Google Gemini** (`gemini-3.5-flash-lite`, `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-3.5-transcribe-live`), **Anthropic Claude** ou **OpenAI / Ollama Local**.

## Como rodar (Windows)
1. Dê **2 cliques em `iniciar.bat`** (cria `.venv`, instala dependências e abre automaticamente em `http://127.0.0.1:8790`).
2. Abra **Configurações** na barra lateral, cole sua chave Gemini ([Google AI Studio](https://aistudio.google.com/apikey)) ou Claude ([Anthropic Console](https://console.anthropic.com/settings/keys)) e clique em **Testar conexão**.
3. Para conectar o celular no Wi-Fi pela primeira vez, rode `liberar_celular.bat` como Administrador se o Firewall do Windows bloquear a porta HTTPS (`8791`).

> **Privacidade:** A pasta `data/` (chaves de API, reuniões, áudios, certificados locais e agenda) é ignorada pelo `.gitignore` e nunca sobe para o GitHub.
