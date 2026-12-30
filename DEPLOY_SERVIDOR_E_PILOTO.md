# Guia de Hospedagem e Piloto — AURA 2 CORP (Grupo CPA)

O **AURA 2 CORP** roda no mesmo código em **3 modos** — sem reescrever nada:

---

## Modo 1 — Piloto Local no seu PC (atual)

Ideal para demonstração rápida e uso na sua bancada.

1. Dê duplo clique em **`iniciar.bat`** (ou no atalho **AURA 2 CORP** na Área de Trabalho).
2. Ele abre direto no navegador sem pedir senha (`AURA_ACCESS_PASSWORD` não definida).
3. **Para testar a tela de login no seu PC** (opcional), abra o PowerShell na pasta do projeto e rode:
   ```powershell
   $env:AURA_ACCESS_PASSWORD="cpa2026"
   .\.venv\Scripts\python.exe app.py
   ```
4. **Celular na mesma rede do PC:** se o TI liberar a porta `8791` no firewall e o celular estiver na mesma sub-rede do PC, escaneie o botão **Celular (QR Code)**.

---

## Modo 2 — Piloto em Nuvem com HTTPS (celular em 4G ou qualquer Wi-Fi)

Ideal para você usar o **microfone do celular** imediatamente na sala de reunião ou fora da empresa, instalado como aplicativo (**PWA**), sem depender da rede interna nem do firewall do PC.

### Passo a passo no Render (gratuito para piloto, 3 minutos):
1. Crie/entre em [render.com](https://render.com) usando sua conta GitHub.
2. Clique em **New → Blueprint** e selecione o repositório **`rafaelpflugh-glitch/AURA-2-CORP`** (ele já lê o arquivo `render.yaml` automaticamente).
3. Preencha as 2 variáveis solicitadas:
   - `AURA_ACCESS_PASSWORD`: escolha uma senha forte para proteger seu piloto.
   - `GEMINI_API_KEY`: sua chave do Gemini.
4. Aguarde ~2 minutos o build finalizar. O Render gera um link **HTTPS válido** (ex.: `https://aura-2-corp-cpa.onrender.com`).
5. Abra esse link no **Chrome (Android)** ou **Safari (iPhone)** → digite a senha → toque em **Adicionar à tela inicial** (ou **Instalar App** no menu lateral).
   - O microfone funciona na hora sem aviso de certificado!
   - Funciona no 4G, no Wi-Fi Convidados da CPA e em casa.

> **Nota sobre plano gratuito do Render:** no plano Free o servidor hiberna após 15 min sem uso (leva ~30s para acordar no primeiro acesso) e o disco não é permanente entre reinícios. Para uso definitivo com histórico fixo, use o **Modo 3 (Servidor da CPA)**.

---

## Modo 3 — Produção no Servidor Interno da CPA (Entrega para o TI)

Ideal para virar ferramenta oficial da empresa: 100% dentro da infraestrutura da CPA, dados persistentes em disco local, sem mensalidade de nuvem e integrado ao SharePoint/Nextcloud da rede.

### Requisitos no servidor da CPA:
- Docker + Docker Compose instalados (Linux ou Windows Server).

### Subindo em 3 comandos:
```bash
git clone https://github.com/rafaelpflugh-glitch/AURA-2-CORP.git
cd AURA-2-CORP
cp .env.example .env
# Edite o .env definindo AURA_ACCESS_PASSWORD e GEMINI_API_KEY
docker compose up -d --build
```

> **Senha obrigatória:** em modo servidor (Docker/nuvem) o AURA não inicia sem `AURA_ACCESS_PASSWORD` ou com a senha de exemplo do `.env.example`. O motivo aparece no log do container.

### Recomendações para o TI:
- **HTTPS interno:** colocar atrás de **Nginx**, **Caddy** ou **Traefik** com certificado interno/Let's Encrypt (ex.: `https://aura.cpa.local` ou `https://aura.cpagrupo.com.br`) para liberar o microfone nos celulares e notebooks sem avisos.
- **Pasta SharePoint / Nextcloud:** descomentar a linha de volume no `docker-compose.yml` e apontar `AURA_SHAREPOINT_FOLDER=/app/sharepoint` no `.env` para que todas as atas e entregáveis caiam direto na pasta da rede.
- **Backup:** fazer backup apenas da pasta `./data` (contém reuniões, áudios e configurações).
