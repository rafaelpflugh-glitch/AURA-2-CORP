# AURA 2 CORP — Assistente Executivo Corporativo (Grupo CPA) · v2.0

Assistente executivo corporativo desenvolvido em **Python (FastAPI) + Interface Web PWA (Obsidian & Glass)** para o **Grupo CPA** — projetado para reuniões presenciais, online ou híbridas, atas executivas, organização de processos/qualidade, colaboração em sala (**AURA Meet**) e privacidade LGPD por padrão.

---

## Principais Recursos (v2.0)

* **Secretária de verdade:** tela **Hoje**, combinados da reunião conferidos antes de ir para a agenda, POP por entrevista, memória com fonte e data, rotina do dia com avisos no Windows e o modo **Pensar comigo**.
* **Motor de IA em 4 Slots Independentes (`Minha AURA`):**
  * **1. Escuta (STT):** Groq Whisper (`whisper-large-v3-turbo` grátis com glossário CPA), Gemini Live, OpenAI Whisper, Deepgram ou local;
  * **2. Cérebro Rápido:** Groq (`openai/gpt-oss-120b` / `qwen/qwen3.8-27b`), Gemini Flash-Lite, Claude, OpenAI, OpenRouter ou Ollama local;
  * **3. Cérebro Pesado (Atas, Mermaid & RACI):** Gemini 4 Hydrogen, Gemini 4 Neon (raciocínio alto), Claude, OpenAI ou Ollama local;
  * **4. Voz Natural (TTS):** Edge TTS neural PT-BR (`Thalita`, `Francisca`, `Antonio`) com streaming frase a frase, limpeza automática de Markdown e botão **▶ Testar voz**;
  * **4 Presets em 1 clique:** *Grátis Otimizado*, *Máxima Precisão*, *Equilibrado* e *100% Local (Offline)* com fallback automático em caso de erro `429`.
* **Captação Profissional de Áudio (Mic vs. PC):**
  * Filtros de eco/ruído **ligados no Microfone** e **desligados no Áudio do PC/Aba** (Teams/Meet/Zoom) para nitidez máxima;
  * **VAD leve em CPU + 16 kHz Mono WAV + Overlap de 1,5 s** com deduplicação automática e filtro anti-alucinação Whisper;
  * Injeção do **Glossário Corporativo** e fatiamento automático para arquivos de áudio longos.
* **Identificação de Falantes em 3 Camadas (100% Local · LGPD) & Timestamps Clicáveis:**
  * **Camada 1:** Separação automática por canal (`Mic` = você vs. `PC` = participantes remotos);
  * **Camada 2:** Perfis vocais locais opt-in (`data/voiceprints.json`, cadastro de 15s com consentimento LGPD obrigatório e remoção em 1 clique — nenhuma biometria vai para a nuvem);
  * **Camada 3:** Visitantes agrupados automaticamente com **clipe de 3s (`▶ 3s`)** para reconhecer a voz e renomear em 1 clique;
  * **Timestamps `[MM:SS]` clicáveis** na Ata e na Matriz RACI que levam direto ao trecho exato da transcrição.
* **Fluxo Progressivo de Reuniões & Visual Obsidian & Glass:**
  * **Etapa 1 (Preparar) → Etapa 2 (Ao Vivo com cronômetro, medidor VAD e ★ Marcar) → Etapa 3 (Ata Final, Entregáveis e Exportar ▾)**;
  * **Ata Executiva**, **Fluxograma Visual (Mermaid SVG)**, **Matriz RACI** e **Follow-up (WhatsApp & E-mail)** em 1 clique.
* **Rota Dedicada `/mobile` (1-Mão / Thumb-Zone) + QR Code com Token:**
  * Interface própria para celular na mesa da sala com 3 abas limpas (**Sala · Agenda · Atas**), **Screen Wake Lock** e **fila offline em IndexedDB** com retentativa exponencial se o Wi-Fi oscilar.
* **`AURA Meet` (Sala Multiplayer) + `MeetingBundle` + Aba Privada `🔒 Para Mim`:**
  * Múltiplos aparelhos na mesma sala com **Speaker Lock (`delta_db` +4 dB / 150 ms)** via WebSocket para evitar eco duplicado;
  * Exportação/importação de **`MeetingBundle (.json)`** entre instâncias AURA sem vazar dados privados;
  * **Aba `🔒 Para Mim`:** briefing 100% privado local com suas tarefas, impactos e próximo passo de hoje.
* **Agendamento em Grupo Cego (`A2A Free/Busy`):**
  * Cruza horários livres entre agendas AURA revelando **apenas blocos ocupados anônimos** — zero títulos, nomes ou notas saem da sua agenda.
* **Cofres AES-256-GCM, Escudo LGPD, Cérebro CPA, Visão por Câmera & SharePoint:**
  * Isolamento por setor com criptografia real **AES-256-GCM**, máscara LGPD automática (`PrivacyShield`), leitura de fotos/quadro branco, Radar de Pendências com WhatsApp, Cérebro CPA (RAG com citação), SharePoint Fluxo Automático + Ctrl+V e Backup `.zip` sem chaves.

---

## Como rodar no PC (Windows — Casa ou Trabalho)

1. Baixe ou clone o repositório:
   ```powershell
   git clone https://github.com/rafaelpflugh-glitch/AURA-2-CORP.git
   ```
2. Dê **2 cliques em `iniciar.bat`** (cria `.venv`, instala dependências e abre automaticamente em `http://127.0.0.1:8790`). Para abrir junto com o Windows, ligue a opção em **Minha AURA > Assistente & Lentes**.
3. Clique em **Minha AURA** (canto inferior esquerdo) → aba **IA & Chaves**:
   * Cole sua chave **Google Gemini** ([Google AI Studio](https://aistudio.google.com/apikey)) e/ou **Groq** ([Groq Console](https://console.groq.com/keys)) — ambas têm plano gratuito;
   * Clique em **Testar** em cada uma e depois em **Salvar**.
4. **Celular na mesa da sala (QR Code):**
   * Na primeira vez no Windows, execute **`liberar_celular.bat`** como Administrador (libera portas `8790-8795` no Firewall);
   * Clique em **Celular (QR Code)** no AURA e aponte a câmera do celular no mesmo Wi-Fi (abre direto em `/mobile`).

---

## Testes Automatizados

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

> **Privacidade & Cofre Local:** A pasta `data/` (chaves de API, reuniões, cofres AES-256, áudios, perfis vocais locais, certificados HTTPS e agenda) é 100% local em cada máquina e ignorada pelo `.gitignore` — **nunca sobe para o GitHub**.
