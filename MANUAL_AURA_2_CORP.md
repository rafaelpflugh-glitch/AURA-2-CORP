# AURA 2 CORP — Manual Oficial, Guia de Uso & Segurança de Dados
**Grupo CPA · Versão Beta 1.0**

> [!IMPORTANT]
> **O que é o AURA 2 CORP em uma frase:**  
> É uma **assistente corporativa inteligente própria do Grupo CPA** — acessível no PC e instalada como app (PWA) no celular — que conversa por voz ou texto, escuta e transforma reuniões em atas e fluxogramas, lê fotos de quadros brancos e erros técnicos, consulta manuais da empresa citando a fonte, cobra pendências no WhatsApp e protege dados sensíveis com **Cofres criptografados AES-256-GCM** e **Escudo LGPD**.

---

## 1. Por que o AURA 2 CORP existe (e o que resolve na CPA)

No dia a dia de uma empresa de tecnologia e serviços como o Grupo CPA, o conhecimento crítico costuma se perder em três lugares:
1. **Reuniões sem memória viva:** decisões, prazos e responsáveis ficam soltos em cadernos ou no WhatsApp e acabam esquecidos na semana seguinte.
2. **Processos e manuais espalhados:** códigos de peças, POPs, propostas e erros técnicos exigem tempo procurando em PDFs, planilhas e pastas diferentes.
3. **Risco de vazamento de dados:** funcionários acabam colando dados de clientes, contratos e CPFs em ferramentas gratuitas públicas sem controle da empresa.

O **AURA 2 CORP** resolve os três problemas em **uma única plataforma sob controle da CPA**, rodando no PC piloto, na nuvem protegida ou no **servidor interno da própria empresa (Docker)** — sem mensalidade por usuário.

---

## 2. Mapa Completo das Funções e Como Usar

O sistema é organizado em **4 telas limpas** (no PC na barra lateral e no celular na barra inferior): **Hoje**, **Reuniões**, **Agenda** e **Mais** (Memória, Cérebro CPA, pendências, foto, SharePoint, tradução, cofres, celular e chamada por voz).

### 2.1 Tela Inicial **Hoje**
Responde a uma pergunta: **o que importa agora?**
- **Próxima reunião**, com o que está em aberto com aquelas pessoas e o que foi decidido da última vez.
- **Para resolver:** o que venceu ou vence hoje. Marque como feito no círculo ou toque em **Remarcar**.
- **Nova reunião, Criar POP e Pensar comigo**, e o campo para falar ou escrever.
- **Você pede, ela executa:** digite ou fale naturalmente no campo inferior e a AURA decide sozinha o que fazer, devolvendo **cartões interativos clicáveis**:
  - *"Vou entrar em reunião agora sobre Qualidade e Processos"* → cria a sala com a lente certa e já abre pronta para gravar.
  - *"Me lembra amanhã às 14h de revisar o fluxograma com o chefe"* → agenda na hora e entrega o cartão **Ver na Agenda**.
  - *"Gera o fluxograma da minha última reunião"* → gera o diagrama visual e entrega o botão **Ver Fluxograma**.
  - *"O que combinamos com o Alex sobre os manuais?"* → responde com a reunião e a data de onde tirou.
  - *"Passa a visita para sexta às 15h"* → remarca o mesmo compromisso. Se houver mais de um parecido, ela pergunta qual.
  - *"Lembra que o Alex prefere mensagem de manhã"* → guarda na memória (veja e apague em **Mais > Memória**).
  - *"O que diz nossa proposta sobre telemetria?"* → consulta o **Cérebro CPA** e responde citando o arquivo exato.
- **Envio inteligente de arquivos (clipe):**
  - **Imagem** → salva no SharePoint/Ctrl+V e analisa automaticamente com Visão AURA.
  - **Áudio** → cria nova reunião no cofre ativo e transcreve automaticamente.
  - **PDF / Excel / CSV / MD / TXT** → anexa e lê o conteúdo para consulta imediata.

#### Combinados da reunião
Depois da ata, a AURA mostra decisões, tarefas, responsáveis e datas para você conferir. Só o que você confirmar vai para a agenda, o Radar e a ata. As mensagens de WhatsApp para cada responsável ficam prontas; quem envia é você.

#### Criar POP por entrevista
A pessoa conta, falando ou escrevendo, como faz o trabalho. A AURA faz uma pergunta por vez sobre o que faltou e monta o POP de uma página com fluxograma, pronto para imprimir. O que não foi dito aparece em **Falta confirmar**. Sai sempre como **rascunho**: revise com quem faz o trabalho.

#### Pensar comigo
Para decidir algo. Ela questiona a ideia, um ponto por vez, em vez de só concordar. **Fechar plano** transforma a conversa em um plano curto.

#### Rotina do dia (Windows)
Em **Minha AURA > Assistente & Lentes**: resumo da manhã, aviso 10 minutos antes de reunião com pendências e fechamento do dia. Ali também fica **Abrir a AURA junto com o Windows** (vem desligado) e **Encerrar a AURA neste PC**. Os avisos só saem com a AURA aberta e não gastam IA.

### 2.2 **Falar ao Vivo** & **Chamar "AURA"** (Voz Bidirecional estilo Alexa)
- **Falar ao Vivo (`gemini-3.8-live`):** conversa falada em tempo real (resposta em voz natural em menos de 1 segundo).
  - **Conversa livre (pausa longa):** espera **1,6 segundos de silêncio** antes de responder — você respira e conclui sua frase sem ser cortado; se falar por cima dela, ela para na hora para te ouvir.
  - **Tocar p/ falar (zero corte):** ideal para bancada ou ambiente barulhento — toque para falar o tempo que quiser e toque em **Terminar fala e enviar**.
  - **Ações por voz:** enquanto conversa, ela agenda compromissos, consulta o Radar de Pendências, pesquisa manuais no Cérebro CPA, anota ideias na reunião aberta e envia recados pro SharePoint.
- **Chamar "AURA" (modo sentinela estilo Alexa):**
  - Em **Mais**, toque 1 vez em **`Chamar "AURA"`** → o botão fica verde (**`Ouvindo "AURA"…`**) com **custo zero de API** enquanto espera e ativa o **Screen Wake Lock** para a tela do celular não apagar na mesa/bancada.
  - Diga **`"AURA"`** ou **`"Ei, AURA"`** → toca o som suave de ativação e abre imediatamente a conversa por Voz ao Vivo (ou diga **`"AURA, iniciar reunião"`** para abrir uma sala na hora).
  - *Nota técnica:* no navegador/PWA funciona com o app aberto na tela (com tela travada no bolso, Android/iOS bloqueiam microfone de sites por segurança do sistema).

### 2.3 **Ler Foto / Câmera** (Visão Inteligente)
Toque em **Mais > Ler foto** (no celular já abre a câmera traseira). Se quiser orientar a leitura, digite uma frase antes no campo de mensagem:
- **Quadro branco ou rascunho em papel:** lê o esquema, renderiza o **Fluxograma visual (Mermaid)** direto no chat e traz o botão **`Salvar Fluxograma como Reunião`**.
- **Erro no visor de impressora, etiqueta de série ou placa na bancada:** extrai **Modelo, Série e Código de Erro** em cartões estruturados, lista o passo a passo de diagnóstico técnico e entrega o botão **`Copiar Chamado / WhatsApp`**.
- **Nota fiscal / documento fotografado:** lê e resume os campos principais.
- Além da análise, toda foto também é salva na ponte **SharePoint / Ctrl+V**.

### 2.4 **Reuniões** (Sala de Reunião, Atas Executivas e Entregáveis)
- **Gravar ao vivo:** escuta pelo microfone da sala, áudio do PC/aba (reuniões online) ou ambos, salvando o áudio localmente e transcrevendo em tempo real.
- **5 Lentes Especializadas:** *Soluções Digitais & Negócios*, *Qualidade & Processos CPA*, *Executiva & Diretoria*, *Comercial & Clientes* e *Geral*.
- **Analisar & Gerar Ata (~4–5s):** gera resumo executivo, resoluções (clicáveis entre *Aprovada / Pendente / Revisitar*), ideias, riscos e encaminhamentos com dono e prazo.
- **Edição inline & PDF Timbrado CPA:** edite a Ata direto na tela, salve em `.md` ou clique em **PDF** para imprimir/salvar com cabeçalho corporativo **GRUPO CPA · AURA 2 CORP**.
- **Entregáveis em 1 clique:** **Fluxograma Visual (SVG/Mermaid)**, **Matriz RACI** e **Follow-up pronto para WhatsApp/E-mail**.
- **Anexos na Pauta:** anexe PDFs ou planilhas antes da reunião para a IA cruzar com o que foi falado.

### 2.5 **Radar Visual de Pendências**
Toque em **Mais > Todas as pendências**:
- Junta automaticamente **todos os encaminhamentos e decisões pendentes de todas as reuniões** do cofre ativo + prazos da Agenda.
- Mostra KPIs visuais (**Abertas**, **Atrasadas**, **Para hoje**, **Concluídas**), filtro por responsável e checkbox de conclusão.
- Botão **`WhatsApp`** (e **`Copiar`**): abre a mensagem de cobrança educada já redigida citando a reunião e o prazo combinado.

### 2.6 **Cérebro CPA** (Base de Conhecimento Privada com Citação)
Toque em **Mais > Cérebro CPA**:
- Indexa automaticamente PDFs, planilhas Excel (`.xlsx`/`.xlsm`), `.csv`, `.md` e `.txt` da sua pasta **SharePoint** + qualquer manual, POP ou tabela de **Part Numbers** que você subir em **`+ Subir documento`**.
- Faz busca otimizada para códigos técnicos (Part Numbers, modelos de máquinas, códigos de erro `SCxxx`) e responde **exclusivamente com base nos documentos**, sempre citando **`[NomeDoArquivo · Página/Aba]`**.
- Funciona tanto na janela do Cérebro CPA quanto perguntando direto na **AURA Home** ou pela **Voz ao Vivo**.

### 2.7 **Agenda Inteligente**
- Calendário visual mensal, filtros (*Próximos / Hoje / Concluídos / Todos*), modo **Discreto** (oculta títulos sensíveis em alertas na tela compartilhada) e botão **Abrir sala** (transforma uma reunião agendada em sala de gravação em 1 clique).
- Aceita comandos naturais em uma única frase (ex.: *"tenho dentista essa semana, ainda não marquei; reunião com o chefe terça às 14h"*).

### 2.8 **SharePoint · Fluxo Automático & Ponte Ctrl+V**
- Conecta sua pasta sincronizada (OneDrive / SharePoint / Nextcloud) com estrutura padronizada (`01_Entrada_Celular`, `02_Atas`, `03_Entregaveis`, `04_Documentos_Pauta`).
- **Fluxo Automático (zero gerenciamento manual):** monitora a entrada a cada 4 segundos — imagens/textos curtos vão pro Ctrl+V do Windows (no PC local), PDFs/planilhas vão para `04_Documentos_Pauta` e áudios viram reunião transcrita + Ata arquivada por Ano-Mês.
- **Ponte Rápida Celular ↔ PC:** envie texto ou foto do celular direto para o **Ctrl+V** do PC ou consulte pelo painel de Clips.

---

## 3. Segurança de Dados & LGPD (Arquitetura em 5 Camadas)

A segurança do **AURA 2 CORP** foi desenhada para passar com tranquilidade pela avaliação da **Diretoria e do TI da CPA**.

```mermaid
flowchart TD
    U["Usuário (PC ou Celular PWA)"] -->|"HTTPS / TLS + Cabeçalhos HTTP"| C1["Camada 1: Login Corporativo (Cookie HttpOnly HMAC + Trava Brute-Force)"]
    C1 --> C2["Camada 2: Cofres Corporativos (Isolamento de Memória + AES-256-GCM em Disco)"]
    C2 -->|"Reunião 100% Local?"| LOCAL["Processamento 100% Local / Ollama (Zero Nuvem)"]
    C2 -->|"Usa IA em Nuvem"| C3["Camada 3: Escudo LGPD (Mascara CPF, CNPJ, E-mail, Telefone, Cartão e Termos CPA)"]
    C3 -->|"Apenas texto anonimizado (store=False)"| IA["API de IA (Gemini / Claude / Local)"]
    IA -->|"Restaura localmente"| C2
```

### Camada 1 — Controle de Acesso & Proteção de Rede
- **Tela de Login Corporativa (opcional via `AURA_ACCESS_PASSWORD`):**
  - No piloto local do seu PC, abre direto sem atrito; em servidor/nuvem, bloqueia **todas** as APIs REST e WebSockets (`/ws/live-transcribe` e `/ws/voice-assistant`) com HTTP `401` / código `4401` até autenticar.
  - Sessão mantida em **cookie `HttpOnly` + `SameSite=Lax` + `Secure` (em HTTPS)** assinado com **HMAC-SHA256** vinculado ao hash da senha (trocar a senha invalida automaticamente todas as sessões antigas).
  - **Proteção contra força bruta:** bloqueio temporário por IP após 8 tentativas incorretas em 5 minutos.
- **Cabeçalhos de Segurança HTTP:** todas as respostas incluem `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` (anti-clickjacking), `Referrer-Policy: no-referrer` e `Permissions-Policy` restritiva.

### Camada 2 — Cofres Corporativos & Criptografia Real **AES-256-GCM**
- **Isolamento por Setor:** reuniões ficam separadas em Cofres (*Geral CPA*, *Diretoria*, *Qualidade & Processos*, *Técnica & Bancada*, *Comercial & Clientes*, ou cofres personalizados).
- **Memória da IA estritamente isolada:** o copiloto só cruza histórico dentro do **mesmo cofre** — assuntos da Diretoria nunca vazam para Comercial ou Bancada.
- **Criptografia autenticada real em disco (`services/vaults.py`):**
  - Ao proteger um cofre com senha (ex.: *Diretoria*), a chave de 256 bits é derivada via **PBKDF2-HMAC-SHA256 (200.000 iterações + salt aleatório de 128 bits)**.
  - **Reuniões (título, falas, atas, anexos, entregáveis) e áudios gravados** são gravados em disco com **AES-256-GCM** (nonce único de 96 bits por gravação).
  - **Zero senha em disco:** nem a senha nem a chave derivada são salvas no servidor; a chave existe **apenas em memória RAM** enquanto o cofre está destrancado. Clicou em **Trancar** ou reiniciou o servidor → chave apagada e cofre retorna HTTP `423 Locked`.
  - **Bloqueio de vazamento para pasta comum:** cofres criptografados desativam automaticamente o auto-envio de atas/entregáveis para pastas abertas do SharePoint.
  - **Auditoria ao vivo:** clique no selo **`AES-256`** na barra superior de uma reunião protegida para exibir o `Nonce` e o `Ciphertext` reais gravados no disco.

### Camada 3 — Escudo de Privacidade LGPD & Modo 100% Local
- **Escudo LGPD reversível (`services/privacy_shield.py`):** antes de qualquer texto sair para uma IA em nuvem, mascara automaticamente **CPFs, CNPJs, e-mails, telefones, cartões de crédito, chaves de API e termos confidenciais customizados da CPA** (ex.: nomes de clientes estratégicos) por tokens neutros (`[CNPJ_1]`, `[TERMO_1]`) e restaura localmente na volta.
- **`store=False` na API:** solicita que o provedor não armazene o histórico da interação.
- **Trava "Reunião 100% Local":** checkbox por reunião que bloqueia qualquer envio à nuvem.
- **Troca livre de provedor:** suporta **Google Gemini**, **Anthropic Claude** ou **Ollama 100% offline** rodando dentro do servidor da CPA.

### Camada 4 — Backup Seguro sem Vazamento de Credenciais
- Em **Configurações → Backup & Migração Segura (.zip)**, você exporta ou restaura todo o histórico de reuniões, cofres, agenda, radar e Cérebro CPA em 1 clique.
- **Regra de segurança do Backup:** reuniões de cofres protegidos continuam **100% criptografadas em AES-256-GCM** dentro do `.zip`, e **chaves de API (`config.json`), segredos de sessão (`.session_secret`) e certificados nunca entram no arquivo**.

### Camada 5 — Transparência: Piloto Beta vs. Oficialização na CPA

| Critério | Piloto Beta Atual (Render Free / PC) | Produção Oficial (Servidor Interno CPA + TI) |
| :--- | :--- | :--- |
| **Onde ficam os dados** | Container efêmero (Render) ou disco do PC | **100% no servidor próprio da CPA** (Docker Compose) |
| **Persistência / Backup** | Usar botão **Baixar Backup (.zip)** antes de encerrar testes | Volume persistente `./data` + rotina diária do TI |
| **Política da API de IA** | *Free Tier* (R\$ 0,00 — Google pode usar dados p/ melhoria; **não colocar dados reais ultraconfidenciais sem Escudo LGPD**) | *Paid Tier* corporativo (Google garante contratualmente **não treinar com dados da empresa**) ou **Ollama 100% offline** |
| **Acesso Mobile** | Link HTTPS + Senha de ambiente (`AURA_ACCESS_PASSWORD`) | Domínio interno HTTPS (`https://aura.cpagrupo.com.br`) + usuários por setor |

> [!WARNING]
> **Boas práticas durante o Piloto Beta:** enquanto estiver usando o plano gratuito (*Free Tier* da API + Render Free), utilize o sistema para testes, demonstrações e reuniões sem segredos críticos de clientes, mantenha o **Escudo LGPD sempre ligado** e faça **Baixar Backup (.zip)** caso crie conteúdo que queira preservar. Na oficialização com o TI, migre o mesmo pacote via `docker compose up -d --build` para o servidor interno da CPA com chave *Paid Tier* ou IA local.

---

## 4. Custos & Controle Financeiro

- **No piloto atual:** **R\$ 0,00** (Render Free + Gemini Free Tier + escuta `"Chamar AURA"` 100% local).
- **Em produção na CPA (servidor próprio + Gemini Paid Tier):** sem mensalidade por usuário — paga-se apenas por uso real (ex.: ~R\$ 0,02 por ata/análise no `gemini-3.5-flash-lite`, ~R\$ 1,70 por hora de transcrição dedicada ou R\$ 0,00 usando transcrição do navegador).
- **Painel discreto de gastos:** em **Configurações → Consumo & Gastos Estimados da API (interno)** (recolhido por padrão), você acompanha chamadas, tokens, minutos de áudio e custo simulado em **R\$** e **US\$** por recurso.

---

## 5. Guia Rápido de Bolso (Como Começar em 2 Minutos)

1. **No celular (4G ou qualquer Wi-Fi):** abra `https://aura-2-corp-cpa.onrender.com`, digite sua senha e toque em **Adicionar à tela inicial** (vira o app **AURA CPA**).
2. **No PC:** dê duplo clique no atalho **AURA 2 CORP** na Área de Trabalho (ou acesse o mesmo link da nuvem se quiser sincronizado com o celular).
3. **Teste os 5 comandos que resumem o sistema:**
   - Toque em **`Falar ao vivo`** (ou ative **`Chamar "AURA"`** e diga *"Ei, AURA"*).
   - Toque em **`Ler Foto / Câmera`** e fotografe um papel rabiscado ou tela de equipamento.
   - Escreva no campo central: *"Me lembra amanhã às 10h de apresentar a AURA pro chefe"*.
   - Abra **`Cérebro CPA`**, suba 1 documento/manual e faça uma pergunta sobre ele.
   - No menu lateral, clique em **Geral CPA → Gerenciar / Criar cofre…**, proteja **Diretoria** com **AES-256** e clique no selo **`AES-256`** no topo de uma reunião para ver a criptografia real em disco.
