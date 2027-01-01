<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/kobracontrol-hero-dark-pt-BR.png">
    <img alt="Kobra Control: controle a Anycubic Kobra X pelo OrcaSlicer na sua rede" src="assets/readme/kobracontrol-hero-light-pt-BR.png" width="100%">
  </picture>
</p>

<h1 align="center">🟣 Kobra Control</h1>
<p align="center"><b>Controle sua impressora Anycubic Kobra pelo OrcaSlicer na sua rede.</b><br><sub>Um plugin para o OrcaSlicer · by bloodf</sub></p>

<p align="center">
  <a href="https://cloud.orcaslicer.com/p/59c786285255"><img alt="Instalar pelo Orca Cloud" src="https://img.shields.io/badge/Orca_Cloud-Instalar-6240c8?style=for-the-badge"></a>
  <a href="https://github.com/bloodf/kobracontrol/releases/latest"><img alt="Última versão" src="https://img.shields.io/github/v/release/bloodf/kobracontrol?style=for-the-badge&color=6240c8"></a>
  <img alt="OrcaSlicer 2.5+" src="https://img.shields.io/badge/OrcaSlicer-2.5%2B-555?style=for-the-badge">
  <a href="LICENSE"><img alt="Licença" src="https://img.shields.io/github/license/bloodf/kobracontrol?style=for-the-badge&color=555"></a>
</p>

<p align="center">
  <a href="#-instalação">Instalação</a> · <a href="#-recursos">Recursos</a> · <a href="#-como-usar">Como usar</a> · <a href="#-perguntas-frequentes">Perguntas frequentes</a> · <a href="README.md">English</a>
</p>

## ✨ O que faz

O Kobra Control (`kobracontrol`) é um plugin do OrcaSlicer 2.5 para impressoras Anycubic com modo LAN: a Kobra X e, em caráter experimental, a Kobra 3, Kobra 3 V2, Kobra 3 Max, Kobra 3 Max V2, Kobra S1, Kobra S1 Max e Kobra 4. Ele fala direto com a impressora pela rede local, e o Imprimir e o Enviar do próprio OrcaSlicer chegam à impressora por ele sem mudar nenhuma configuração do OrcaSlicer: o Kobra Control abre a janela de preparação dele e inicia a impressão. O modo de agentes de impressora do OrcaSlicer é opcional e o melhor é deixá-lo desligado: assim, a aba Device do OrcaSlicer mostra a página completa do Kobra Control. Ele também cria a aba **Kobra Control**, com painel, câmera, os slots de filamento do ACE, os arquivos da impressora e o Spoolman. Não precisa de conta na nuvem nem de pacotes Python extras; uma conexão opcional pela Anycubic Cloud atende impressoras sem modo LAN.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/kobracontrol-dashboard-dark-pt-BR.png">
    <img alt="O Painel durante uma impressão: 37 % concluído, tempo restante, temperaturas do bico e da mesa, a imagem da câmera e os slots de filamento" src="assets/readme/kobracontrol-dashboard-light-pt-BR.png" width="100%">
  </picture>
</p>

## 📦 Instalação

O Kobra Control está no Orca Cloud: abra [a página do plugin](https://cloud.orcaslicer.com/p/59c786285255) e assine. Assinar baixa o plugin, mas não o liga. Depois, no OrcaSlicer (os menus aparecem aqui com os nomes em inglês):

1. Abra a lista de plugins. No macOS: **File > Plugins** na barra de menus no topo da tela. No Windows e no Linux: clique na pequena seta **▾** ao lado de **File**, no canto superior esquerdo da janela do OrcaSlicer, e depois em **Plugins** (lá ele não fica dentro do menu File).
2. A primeira coluna da lista se chama **Activate**. Marque a caixa dessa coluna na linha do **Kobra Control**.
3. Permita o que o OrcaSlicer pedir. A aba **Kobra Control** aparece ao lado de Prepare, Preview e Device.

Para desligar, desmarque a mesma caixa. Para remover, selecione **Kobra Control** na mesma lista e desinstale por lá, ou cancele a assinatura no Orca Cloud.

A partir de um arquivo (os menus do OrcaSlicer aparecem aqui com os nomes em inglês):

1. Baixe `kobracontrol_any.whl` da [última versão](https://github.com/bloodf/kobracontrol/releases/latest).
2. No OrcaSlicer, abra a lista de plugins (macOS: **File > Plugins**; Windows e Linux: a seta **▾** ao lado de **File** > **Plugins**), escolha **Install local plugin** e o arquivo.
3. Marque a caixa dele na coluna **Activate** e permita o que o OrcaSlicer pedir. A aba **Kobra Control** aparece ao lado de Prepare, Preview e Device.

| Requisito | Detalhe |
|---|---|
| OrcaSlicer | 2.5.0 ou mais novo, na versão oficial. Não precisa de versão modificada. |
| Impressora | Uma impressora Anycubic da lista abaixo na mesma rede, com o modo LAN ligado. A Kobra X foi conferida no firmware 2.0.2.8. |
| `ffmpeg` | Opcional. A aba Kobra Control mostra a câmera com o player embutido; o `ffmpeg` só é necessário quando esse player não consegue (uma transmissão RTSP, ou um sistema sem suporte a vídeo H.264, possível no Linux). A câmera da aba Device funciona sem ele. |
| Anycubic Slicer Next | Não é necessário. O certificado de cliente que a impressora exige vem no plugin. |
| Spoolman | Opcional, para acompanhar as bobinas. |

### Impressoras suportadas

A impressora diz qual é o seu modelo quando o Kobra Control entra, e o Kobra Control usa os limites desse modelo (principalmente as temperaturas máximas de bico e mesa que ele deixa definir). Todas estas impressoras usam o mesmo protocolo LAN segundo todas as fontes públicas (Kobralink, KX-Bridge, Rinkhals, anycubic_ha_local), mas só a Kobra X foi testada com o Kobra Control. As outras são **experimentais: testadores são bem-vindos**. Se você tem uma, [abra uma issue](https://github.com/bloodf/kobracontrol/issues) contando o que funcionou e o que não funcionou. A tabela completa e as fontes estão em [docs/models.md](docs/models.md) (em inglês).

| Impressora | Código do modelo | Situação | Bico / mesa máx. |
|---|---|---|---|
| Kobra X | 20030 | Conferida (firmware 2.0.2.8) | 320 / 120 °C |
| Kobra 3, Kobra 3 Combo | 20024 | Experimental | 300 / 110 °C |
| Kobra 3 V2 | 20027 | Experimental | 300 / 110 °C |
| Kobra 3 Max | 20026 | Experimental | 300 / 90 °C |
| Kobra 3 Max V2 | 20032 | Experimental | 300 / 90 °C |
| Kobra S1, Kobra S1 Combo | 20025 | Experimental | 320 / 120 °C |
| Kobra S1 Max | 20029 | Experimental | 350 / 120 °C (câmara 65 °C, experimental) |
| Kobra 4 | 20028 | Experimental | 300 / 100 °C |

As famílias Kobra 3 e Kobra S1 aceitam só um app por vez pela rede local. Se o Anycubic Slicer Next, o Home Assistant ou o Kobralink estiver conectado, o Kobra Control avisa e espera você apertar **Tentar agora**, em vez de tentar sem parar. Uma impressora que informa um código de modelo fora desta lista conecta só para leitura: você vê o status e os arquivos, mas aquecer, mover, filamento e imprimir ficam desligados até o modelo ser adicionado. A série Kobra 2 não tem modo LAN no firmware original: ela funciona pela Anycubic Cloud (abaixo).

### Anycubic Cloud (opcional, experimental)

**Você pode usar a Anycubic Cloud diretamente pelo OrcaSlicer sem instalar nem abrir o Anycubic Slicer Next.** Para a Kobra 2, Kobra 2 Pro, Plus ou Max, ou uma impressora em modo nuvem, ative **Ajustes > Anycubic Cloud**. Escolha **Entrar na Anycubic** e faça login no navegador. Copie para o Kobra Control o endereço final que começa com `https://login/?code=`, mesmo que a página não abra. Escolha a impressora pelo nome. O [guia de configuração](docs/setup.md#anycubic-cloud) explica as etapas e a confirmação antes de imprimir.

O Kobra Control nunca vê sua senha. Ele salva a sessão para a próxima vez que você abrir o OrcaSlicer e tenta se reconectar após falhas temporárias de rede. Os Ajustes mostram a validade do login e avisam nas últimas duas semanas. Se a Anycubic recusar uma sessão renovada, entre novamente. Se você já tem o Anycubic Slicer Next, escolha **Importação opcional do Anycubic Slicer Next** para usar o login salvo.

| Pela nuvem | |
|---|---|
| Funciona | Status (temperaturas, trabalho, progresso), os slots do ACE (carregar e descarregar filamento, editar um slot, alimentação automática; a nuvem não informa o filamento restante, então ele aparece como desconhecido), imprimir pelo OrcaSlicer ou pela aba, pausar, retomar e parar (pausar e retomar perguntam antes), a aba Arquivos (seus arquivos da Anycubic Cloud, os arquivos da própria impressora e do pendrive: listar, imprimir, apagar), as opções de impressão que a Anycubic Cloud lista para o seu modelo (experimental: nivelamento automático, compensação de vibração, calibração de fluxo e time-lapse, a mesma lista que o Anycubic Slicer Next 2.0.0.7 usa; um modelo sem nenhuma não recebe nenhuma), a luz (experimental: botões ligar e desligar, já que a nuvem não informa o estado dela; se a luz não mudar, sua impressora ainda não aceita isso pela nuvem), a câmera (experimental: exibida na página pela Agora, como faz o próprio app da Anycubic; no Linux só quando o navegador interno do OrcaSlicer tem WebRTC; no Windows não na aba Kobra Control, que o OrcaSlicer carrega como uma página sem os recursos do navegador de que a câmera criptografada precisa (não é um contexto seguro, então não tem Web Crypto). A aba Device do OrcaSlicer pode mostrá-la ali, ainda sem teste no Windows com uma câmera real: ela precisa dos agentes de impressora desligados, de **Aceitar envios do OrcaSlicer** ligado em Ajustes > Ponte de envio e da Conexão do perfil da impressora apontando para a ponte (Host Type OctoPrint, o endereço e a chave de API da ponte, Device UI vazio). O Kobra Control configura isso sozinho só num perfil sem Printer Agent e sem host de impressão próprio; e ainda não para impressoras cuja câmera na nuvem usa o Amazon Kinesis Video Streams) |
| Desligado até ser confirmado numa impressora real | Temperaturas do bico e da mesa, ventoinha e modo de velocidade durante uma impressão, e a secagem do ACE. Estão prontos, mas desligados, porque aquecem a impressora e ninguém os confirmou numa impressora real ainda. A página os deixa em cinza e diz por quê. |
| Não funciona | Mover, levar à origem, aquecer ou ligar a ventoinha com a impressora parada. São recusados antes de qualquer envio. |
| Vai para a Anycubic | Seu token de login, a lista de impressoras, os arquivos que você imprime (sem alteração) e as ordens de impressão, do ACE, de arquivos e da luz, para `cloud-universe.anycubic.com`, `mqtt-universe.anycubic.com` e o armazenamento de arquivos da Anycubic no Amazon S3 |
| Câmera | A câmera na nuvem é opcional. Quando ativada, a página usa uma autorização da Anycubic para receber vídeo da Agora via WebRTC. |
| Fica no seu computador | `cloud.json` na pasta do plugin (legível só por você no macOS e no Linux), nunca nos logs. **Sair** apaga o arquivo. |

**O risco.** O Kobra Control usa a interface não oficial dos apps da Anycubic, do mesmo jeito que o Anycubic Slicer Next. A Anycubic pode mudá-la ou bloqueá-la a qualquer momento, e usá-la pode violar os termos da Anycubic: sua conta pode ser limitada. Entrar aqui pode encerrar a sessão aberta do Anycubic Slicer Next na mesma conta. Uma impressora em modo LAN não fica na nuvem; use a conexão LAN para ela. Ainda não testado numa impressora real: testadores são bem-vindos. Detalhes em [SECURITY.md](SECURITY.md#anycubic-cloud-opt-in) (em inglês).

### Rinkhals (experimental)

Uma Kobra 3, Kobra S1 ou S1 Max com o [Rinkhals](https://github.com/rinkhals-community/Rinkhals), o firmware da comunidade, funciona sem o modo LAN da Anycubic. Informe o endereço da impressora como sempre: quando o modo LAN não responde e o Moonraker do Rinkhals responde (porta 7125), o Kobra Control se conecta por ele sozinho e o cabeçalho do Painel mostra **Rinkhals**. Status (com as temperaturas), movimentos, a ventoinha, a luz, a câmera, os arquivos da impressora, envios, pausar, retomar e parar e carregar e descarregar filamento do ACE funcionam. Definir as temperaturas do bico e da mesa e a secagem do ACE ficam desligados até serem confirmados numa impressora real: eles aquecem a impressora, e a página os deixa em cinza e diz por quê. Iniciar uma impressão ainda exige o modo LAN na impressora (Configurações > Rede > Modo LAN), porque só assim o Rinkhals entrega a impressão ao software da própria impressora; a página avisa. Editar material e cor de um slot e a alimentação automática não estão disponíveis. Ainda não testado numa impressora real.

### Conferido na impressora

Executado em uma Kobra X real pela camada de serviço do plugin, fora do OrcaSlicer. As datas vêm do [changelog](CHANGELOG.md) e de [docs/protocol.md](docs/protocol.md) (em inglês).

| O que foi conferido | Firmware | Data |
|---|---|---|
| Conexão, credenciais, status, slots do ACE, lista de arquivos, detalhes, envio e exclusão, luz, transmissão da câmera | 2.0.2.8 | 2026-11-14 |
| Homing, movimentos e aquecimento com a impressora parada | 2.0.2.8 | 2026-11-14 |
| Uma impressão a partir de um `.3mf` com mapeamento de slots, detecção do fim e o consumo de filamento do trabalho | 2.0.2.8 | 2026-11-14 |
| Como a impressora responde à busca na rede (SSDP) | 2.0.2.8 | 2026-11-15 |
| Listar os vídeos de time-lapse | 2.0.2.8 | 2026-11-16 |
| Excluir um vídeo de time-lapse | 2.0.2.8 | 2026-11-16 |

Ainda não experimentados na impressora: pausar, retomar, parar, alimentar e recolher filamento, secagem, edição de slot, pular objetos, modo de velocidade, registro de consumo no Spoolman, calibração de fluxo e time-lapse no início da impressão, o painel Impressora e o Print Assist, e as verificações do G-code. Nada foi testado dentro do próprio OrcaSlicer (aba Device, diálogo Print, diálogos de permissão).

O Kobra Control é um projeto independente. Não é feito nem mantido pela Anycubic.

## 🧰 Recursos

<table>
  <tr>
    <td width="50%" valign="top">
      <img alt="A página Ajustes com a conexão respondendo e o certificado pronto" src="assets/orca-cloud/kobracontrol-feature-01-lan-pt-BR.png" width="100%">
      <p><b>Envie impressões pela rede local</b><br>Print e Send funcionam pelos diálogos do próprio OrcaSlicer. A aba encontra a impressora sozinha e o certificado de cliente já vem no plugin.</p>
    </td>
    <td width="50%" valign="top">
      <img alt="O Painel com o progresso e os tempos da impressão e a imagem da câmera" src="assets/orca-cloud/kobracontrol-feature-02-status-pt-BR.png" width="100%">
      <p><b>Acompanhe sua impressão</b><br>Progresso, camada, tempo restante e a hora em que a impressão deve terminar, ao lado de temperaturas, ventoinha, velocidade, luz e câmera.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img alt="Quatro slots do ACE com material, cor, peso restante e secagem a 50 °C" src="assets/orca-cloud/kobracontrol-feature-03-ace-pt-BR.png" width="100%">
      <p><b>Gerencie o filamento de cada slot</b><br>Cada slot da cabeça de impressão e do ACE mostra cor e material, com alimentar, recolher, alimentação automática, secagem e a bobina do Spoolman vinculada.</p>
    </td>
    <td width="50%" valign="top">
      <img alt="A lista de arquivos da impressora e os detalhes do arquivo selecionado: tamanho, tempo, camadas e filamento" src="assets/orca-cloud/kobracontrol-feature-04-files-pt-BR.png" width="100%">
      <p><b>Escolha os arquivos antes de imprimir</b><br>Veja os arquivos da impressora e confira tempo, camadas, filamento e qual slot do ACE imprime cada cor antes de pressionar <b>Iniciar impressão</b>.</p>
    </td>
  </tr>
</table>

| Recurso | O que você tem |
|---|---|
| Imprimir e Enviar | Fatie e clique em **Imprimir**: abre a janela de preparação do Kobra Control (o slot de cada filamento, só o mesmo material, com a bobina do Spoolman, e as opções de impressão) e depois o pequeno diálogo de envio do próprio OrcaSlicer. **Enviar e imprimir** inicia a impressão na hora com essa escolha e acompanha o consumo para os registros elegíveis no Spoolman; **Cancelar** não envia nada; **Exportar G-code** nunca é alterado. Enquanto a impressora imprime, a janela oferece **Só enviar**: o arquivo fica guardado na impressora e você o inicia em **Arquivos** depois. O Kobra Control configura isso sozinho: aponta o perfil da sua impressora Kobra para a ponte de envio dele e adiciona **Kobra print setup** ao perfil de processo (salve os dois). Antes de enviar, ele lê o G-code fatiado e avisa quando falta o bloco de configurações ou uma imagem de prévia em PNG. Para uma Kobra X, a janela cronometra cada troca de filamento a partir das linhas `;;;` do G-code de troca da Anycubic e mostra o tempo de impressão com essas trocas no lugar do tempo fixo por troca do OrcaSlicer, e o peso de filamento com a purga que o OrcaSlicer não conta. **Purga por filamento** mostra metros e gramas por cor. O total corrigido inclui o custo quando há preços disponíveis. Se o arquivo contiver os comandos de todas as trocas e o Kobra Control registrar o consumo, você pode marcar **Incluir essa purga no Spoolman só nesta impressão**. A opção começa desmarcada em cada impressão. Em perfis personalizados sem comandos de troca, a matriz de volumes pode fornecer uma estimativa. Ela não altera o tempo nem o registro no Spoolman. |
| Sincronizar com o projeto | **Sincronizar com o projeto** no cartão Filamento (ou **Plugins > Run**) define os filamentos do projeto a partir de cada slot carregado dos ACEs e do suporte de carretel, na ordem de impressão, com o perfil que o cartão de cada slot mostra. Slots vazios são pulados e nenhum filamento do projeto é apagado. No OrcaSlicer 2.5 as cores e o número de filamentos são ajustados à mão (a mensagem avisa quando); um OrcaSlicer com ferramentas de plugin ajusta isso também. |
| Agente de impressora (opcional) | Com **Use printer agents instead of print hosts** ligado no OrcaSlicer, o id do agente é `kobracontrol`. Depois do diálogo Print do OrcaSlicer, abre a janela de preparação do próprio Kobra Control, então são dois diálogos: o OrcaSlicer não tem como substituir o dele. A janela parte da escolha do OrcaSlicer e mostra o slot de cada filamento (só o mesmo material, com a bobina do Spoolman) e as opções de impressão, e envia exatamente isso. O Send usa só o diálogo do OrcaSlicer. Antes de enviar, ele lê o G-code fatiado e avisa quando falta o bloco de configurações ou uma imagem de prévia em PNG. |
| Aba Device | Status, temperaturas, pausar, retomar, parar, luz, ventoinha, velocidade e câmera na aba Device do próprio OrcaSlicer. Os slots do ACE aparecem ali como slots de filamento, com sincronização e mapeamento no diálogo de impressão. |
| Aba Device sem agentes de impressora | Com os agentes de impressora desligados, a aba Device do OrcaSlicer abre a ponte de envio, que responde com a página completa do Kobra Control. Sincronizar com o projeto, os diálogos de permissão do OrcaSlicer e os ajustes da própria ponte ficam na aba Kobra Control e avisam isso. |
| Painel | A impressão com o progresso e as ações, os slots de filamento, um módulo Controles (temperaturas, ventilador, modo de velocidade, luz), a câmera (no alto à direita por padrão), movimentos e homing e o painel Impressora. Um controle desligado diz o motivo na dica dele. Os avisos ocupam uma linha cada (**Detalhes** mostra o resto) e fecham com um clique; um aviso fechado só volta para um problema novo ou diferente. |
| Seu painel | **Editar layout** no Painel: arraste widgets para movê-los, arraste bordas ou cantos para redimensionar, remova, adicione da lista (também uma leitura de Temperaturas, um registro de Atividade com o que você pediu à impressora e o que ela respondeu, e um atalho para Arquivos) e ajuste os que têm configurações (formato da câmera, linhas do registro, leituras mostradas). Guarde vários layouts com nome e alterne entre eles. Os layouts ficam salvos nas configurações do Kobra Control. |
| Estoque | O estoque de bobinas do Spooler em uma aba própria: escolha um slot à esquerda e use **Vincular** na linha da bobina. |
| Painel Impressora | Firmware, endereço MAC, contadores de impressão, **Renomear** e as chaves do **Assistente de impressão**. |
| Pular objetos | **Pular objetos…** na impressão em andamento: uma imagem da mesa vista de cima, com cada objeto contornado e numerado. Clique num objeto (ou chegue nele com Tab e aperte Espaço) para marcá-lo de vermelho, clique de novo para desmarcar; objetos já pulados ficam cinza. **Pular selecionados** pergunta antes, nomeando os objetos. Os contornos vêm do G-code enviado do OrcaSlicer nesta sessão com **Excluir objetos** ativado (Processo > Outros); para qualquer outro arquivo os objetos aparecem pelo nome. Só na LAN: pela Anycubic Cloud ou pelo Rinkhals a seção diz por que não está disponível. |
| Arquivos | Um navegador de arquivos: busca, ordenação por qualquer coluna, seleção de um ou vários arquivos e **Excluir** de uma vez (caixas de seleção, Shift e Ctrl/Cmd, ou o teclado). O arquivo ativo fica protegido durante a impressão e as pausas, inclusive na exclusão em lote. Se a impressora omitir o local de armazenamento, o arquivo de mesmo nome também fica protegido. Pela nuvem, só é possível excluir arquivos da impressora e do pendrive quando ela estiver ociosa. A Kobra X não tem pastas nem como mover um arquivo, então não há árvore de pastas nem **Mover para**. Selecione um arquivo para ver a imagem, os detalhes e as opções de impressão. Abaixo dos detalhes do arquivo, escolha o slot que imprime cada filamento, como na janela de preparação da impressão (só a mesma família de material; outro tipo, como PLA num slot de PLA Silk, é citado antes de imprimir). Cada filamento começa no slot que a impressora usaria de qualquer jeito, então sem mexer a impressão sai como antes. Pela Anycubic Cloud os slots aparecem para cada ferramenta que os slots carregados imprimem, já que a nuvem não dá detalhes do arquivo; pelo Rinkhals a impressora escolhe os slots sozinha, porque o início da impressão recebe só o arquivo. O painel também avisa quando o arquivo foi fatiado para outra impressora. O botão de impressão aguarda as verificações e a confirmação repete os avisos, inclusive quando a verificação falha. Se o arquivo ou os slots mudarem, confira os detalhes de novo. O Rinkhals só recebe o nome do arquivo, por isso as opções de impressão e os vídeos de time-lapse ficam indisponíveis. |
| Time-lapses | Os vídeos de time-lapse da impressora, como uma segunda lista na aba Arquivos (**Arquivos de impressão** | **Time-lapses** acima da tabela), com impressão, data, duração e tamanho, e **Excluir** para um ou vários. A impressora ainda não oferece um jeito de baixar um vídeo pela rede local. |
| Spoolman | Vincule uma bobina do Spoolman a um slot: escolha a cor e, quando várias bobinas têm essa cor, a bobina (a mais cheia primeiro). Com o registro de consumo ativado, o Kobra Control registra as impressões concluídas que acompanhou por **Enviar e imprimir** ou pelo agente da impressora quando conhece os pesos e as bobinas vinculadas. Quando o Spooler registra o consumo no mesmo servidor, o Kobra Control deixa o registro para ele. Iniciar um arquivo salvo em **Arquivos** não gera registro pelo Kobra Control. Experimental: com um campo de etiqueta definido, uma etiqueta RFID no formato da Anycubic vincula a bobina que tem o SKU dela. |
| Funciona com o Spooler | O [Spooler](https://github.com/bloodf/spooler) transforma seus filamentos do Spoolman em perfis de filamento do OrcaSlicer. Com ele instalado, a aba Estoque mostra o estoque do Spooler. O Kobra Control também funciona ao lado do [Print Calculator](https://github.com/bloodf/orca_print_calculator). |
| Várias impressoras | **Ajustes > Impressoras**: salve cada Kobra que você usa (nome e endereço, ou uma impressora da Anycubic Cloud), renomeie ou remova, ou adicione uma que **Procurar impressoras** encontrou na sua rede ou na sua conta da nuvem. Escolha a impressora em uso no seletor da barra superior ou ao lado de **Iniciar impressão** na configuração de impressão; o Painel, a câmera, os slots, os controles, Arquivos, Imprimir e Enviar seguem essa escolha, que fica lembrada. Cada impressora salva também tem uma chave própria em **Ajustes > Ponte de envio**: cole-a no perfil dessa impressora no OrcaSlicer, e o perfil vai sempre para ela ([como](docs/setup.md#a-key-for-each-printer), em inglês). Sem impressoras salvas, o Kobra Control funciona com uma impressora, como antes. |
| Trocar de instalação | Uma instalação nova pega as impressoras e os ajustes da instalação anterior mais recente do Kobra Control neste computador, uma vez, antes de gravar qualquer coisa, e nunca substitui um arquivo que já tem. Voltar da cópia da Orca Cloud para uma wheel instalada de um arquivo também mantém as impressoras, mas não o login da Anycubic Cloud (entre de novo), e só quando uma única conta Orca tem o Kobra Control aqui, já que o OrcaSlicer não diz a um plugin quem está conectado. |
| Acesso pela web (opcional) | A mesma página num navegador neste computador, na sua rede ou numa VPN como o Tailscale, enquanto o OrcaSlicer roda. Desligado por padrão; veja [Acesso pela web](#acesso-pela-web-opcional). |
| Ajustes | Sete páginas: Conexão (nome, endereço, certificado, Anycubic Cloud), Impressoras (as impressoras salvas), Impressão (padrões de impressão, câmera e caminho do `ffmpeg`), Spoolman, Ponte de envio, Acesso pela web e Geral. Uma chave salva na hora; o que você digita espera por **Salvar ajustes**. Em Geral ficam os Requisitos, uma lista só (a impressora na rede, o login nela, o certificado, os printer agents do OrcaSlicer, o Spoolman, a Anycubic Cloud, o ffmpeg, o Anycubic Slicer Next, o Spooler) que diz OK, Requer atenção ou Opcional para cada um, com o que fazer e **Permitir** para uma permissão do OrcaSlicer que falte; **Verificar de novo** faz uma passada só de leitura por tudo. O idioma também fica ali. Se a impressora apresentar um certificado TLS diferente do anterior, todas as abas mostram um aviso. |
| Plugins > Run | **Check printer connection** informa certificado, credenciais, MQTT e versão do firmware. **Sync Kobra slots to project filaments** faz o mesmo que Sincronizar com o projeto. **Find Anycubic certificate** procura o certificado de cliente e informa o resultado. |

Não há suporte para: um modo sem o OrcaSlicer (o acesso pela web e a Anycubic Cloud precisam do OrcaSlicer aberto), console de G-code pelo protocolo LAN da Anycubic (ele não tem; o console funciona em impressoras alcançadas pelo Rinkhals) e modelos Kobra sem nenhuma rede (a Kobra original, Kobra Go e Neo).

<a id="-como-usar"></a>
## 🛠️ Como usar

1. Ligue o modo LAN na impressora e deixe a impressora e o computador na mesma rede.
2. Abra a aba **Kobra Control**. Ela procura a impressora sozinha. Na primeira vez, o OrcaSlicer pergunta uma vez se o kobracontrol pode se conectar àquele endereço. Permita.
3. Use o **Painel** para acompanhar a impressão, definir temperaturas, ligar a câmera com **Ligar** e alimentar, recolher ou secar filamento.
4. Para imprimir um arquivo guardado na impressora, abra **Arquivos**, pressione **Imprimir** no arquivo, confira o painel e pressione **Iniciar impressão**.
5. Para imprimir pelo próprio OrcaSlicer, selecione o perfil da sua impressora Kobra. O Kobra Control aponta esse perfil para a ponte de envio dele e adiciona **Kobra print setup** ao perfil de processo; salve os dois perfis quando o OrcaSlicer os marcar como alterados. Clique em **Sincronizar com o projeto** no cartão Filamento para trazer os filamentos da impressora para o projeto.
6. Fatie e clique em **Imprimir**. Confira o slot de cada filamento na janela de preparação do Kobra Control e escolha **Enviar e imprimir** no diálogo de envio do OrcaSlicer: a impressão começa.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/kobracontrol-files-dark-pt-BR.png">
    <img alt="A aba Arquivos: três arquivos na impressora e o painel de impressão de desk_organiser_plate_1.gcode, com o aviso de que o slot 2 está com ABS em vez de PETG" src="assets/readme/kobracontrol-files-light-pt-BR.png" width="100%">
  </picture>
</p>

O modo **Use printer agents instead of print hosts** do OrcaSlicer não é necessário, e recomendamos deixá-lo desligado. Desligado, o Kobra Control configura o perfil da impressora sozinho (passo 5) e a aba **Device** do OrcaSlicer mostra a página completa do Kobra Control. Ligue-o só se preferir o diálogo Print e a aba Device do próprio OrcaSlicer (veja [docs/setup.md](docs/setup.md), seção 9, em inglês). Um perfil de impressora que já envia para outro lugar, o Kobralink ou outra ponte Moonraker por exemplo, fica como está: a aba funciona sozinha e o OrcaSlicer continua usando o host desse perfil.

A aba procura a impressora nesta ordem: o endereço em **Ajustes**, se você definiu um; o endereço que ela encontrou antes para o perfil de impressora selecionado; o endereço do próprio perfil, se uma impressora Anycubic em modo LAN responder ali; e por fim uma busca na rede local (SSDP, do jeito que o Anycubic Slicer Next encontra impressoras). Uma impressora encontrada pela busca só é usada depois que você a escolhe.

Depois que a impressão começa, a impressora pode passar muitos minutos em preparação (aquecendo, nivelando e passando pelos slots do ACE) antes da primeira camada. Em um teste isso levou cerca de 11 minutos para uma impressão de 5 minutos. A impressora não travou; enquanto isso o trabalho aparece como imprimindo.

O passo a passo completo e uma tabela de solução de problemas estão em [docs/setup.md](docs/setup.md) (em inglês).

### Acesso pela web (opcional)

Abra a página do Kobra Control num celular, tablet ou outro computador enquanto o OrcaSlicer roda neste.

1. Em **Ajustes > Acesso pela web**, ligue **Servir a página para navegadores**. Ela escuta em `127.0.0.1` (só este computador) até você escolher outra coisa.
2. Clique em **Criar token de acesso** e copie o token. Ele aparece uma vez só; **Novo token** o substitui e desconecta todos os navegadores.
3. Para acessar de outro dispositivo, mude **Escutar em** para **Todas as redes**, ou para **Um endereço deste computador** com o seu endereço do Tailscale (`100.x.y.z`), e clique em **Salvar ajustes**. O OrcaSlicer pode pedir para permitir o endereço.
4. Abra `http://<endereço deste computador>:8780` no navegador e entre com o token. Se usar um nome em vez de um endereço (um nome MagicDNS do Tailscale), adicione-o em **Nomes de host**.

Um navegador conectado vê a impressora, a câmera, os slots, os arquivos e o estoque, e usa os mesmos controles da aba, com as mesmas confirmações. Os ajustes, a escolha da impressora, o certificado, o login da Anycubic Cloud e a câmera dela, Salvar diagnóstico, o console de G-code, renomear a impressora, as chaves do Print Assist, o Trocar do perfil de um slot e o layout do painel ficam no OrcaSlicer; a página no navegador deixa esses controles de fora ou os mostra desligados com "Abra o Kobra Control no OrcaSlicer para isso". A página é HTTP simples: na sua rede, quem conseguir ler o tráfego lê o token e a sessão, então **use o Tailscale ou outra VPN** para acessar de fora e **nunca encaminhe a porta** no roteador. Atrás de um proxy HTTPS como o `tailscale serve`, adicione em Nomes de host o nome que o navegador abre. O OrcaSlicer precisa estar aberto; um modo sem o OrcaSlicer ainda não existe. Detalhes em [SECURITY.md](SECURITY.md#web-access-opt-in).

## 🔒 Privacidade e segurança

### O que o plugin pode acessar

| Permissão do OrcaSlicer | Para que serve |
|---|---|
| Rede: o endereço da impressora e o grupo multicast 239.255.255.250 | HTTP na porta 18910 (credenciais, envio do G-code), MQTT com TLS na porta 9883 (status e comandos) e a busca na rede. O OrcaSlicer pergunta uma vez por impressora encontrada depois. |
| Rede: o endereço do seu Spoolman, só se você definir um | Vínculos de bobina e consumo de filamento. |
| Rede: escuta em `127.0.0.1` (porta 8765 por padrão), para a ponte de envio | Print e Send: o OrcaSlicer entrega o arquivo fatiado a ela como a um host OctoPrint, com a chave dela. Só este computador a alcança. |
| Rede: o host de uma URL da transmissão da câmera que você definir (Ajustes > Câmera) | A imagem da câmera vinda desse programa (`mjpg-streamer` do Rinkhals, go2rtc, um proxy). O OrcaSlicer pergunta quando você salva. |
| Rede: o endereço da impressora nas portas 7125 e 80, para uma impressora com Rinkhals | O Moonraker (status, arquivos, envios, comandos) e a transmissão da câmera que o servidor web dela entrega. |
| Leitura: a pasta temporária do OrcaSlicer | O arquivo fatiado que Print e Send entregam. Ele é lido, verificado e enviado como está, nunca alterado. |
| Leitura: os arquivos do Anycubic Slicer Next, só quando você toca em **Procurar certificado** | O certificado de cliente dele. O OrcaSlicer pergunta antes. |
| Execução: `ffmpeg`, só para a câmera da aba | Transformar a transmissão da impressora em imagens. O OrcaSlicer mostra o comando e pergunta. |
| Rede: `cloud-universe.anycubic.com`, `mqtt-universe.anycubic.com` e os hosts de envio da Anycubic no S3, só com a Anycubic Cloud ligada | Login, lista de impressoras, status, envios e ordens de impressão pela nuvem (opcional). |
| Rede: o host de imagens da Anycubic (`cloud-slice-prod.s3.us-east-2.amazonaws.com`), só com a Anycubic Cloud ligada | As imagens dos seus trabalhos de impressão na nuvem. |
| Rede, a partir da página: os servidores da Agora (`*.agora.io`, `*.sd-rtn.com`, `*.rtesvc.com`, `*.rtnsvc.com`, `*.realtimemesh.com`, `*.sdrtnsvc.com`), só com uma câmera da nuvem ligada | A imagem da câmera pela nuvem, com o canal e o token que a Anycubic Cloud fornece. |
| Seu navegador: a página de login da Anycubic (`uc.makeronline.com`), só quando você aperta **Entrar na Anycubic** | Você faz login lá; o Kobra Control recebe só o endereço em que o navegador parou e troca o código de uso único dele com a Anycubic Cloud pelo login. |
| Leitura: a pasta de logs do Anycubic Slicer Next, só quando você aperta **Usar meu login do Anycubic Slicer Next** | O token de login que ele deixou ali. O OrcaSlicer pergunta antes. |
| Rede: escuta em `127.0.0.1` (ou no endereço que você escolher), só com o Acesso pela web ligado | A página para navegadores que entram com o token de acesso. |
| Threads | O trabalho de rede fora da thread principal do OrcaSlicer. |

Arquivos de impressão e comandos vão para a impressora, vínculos de bobina e consumo vão para o Spoolman, e nada vai para outro lugar, a não ser que você ligue a Anycubic Cloud: aí eles vão para a Anycubic, para as suas impressoras da nuvem. Não há telemetria nem coleta de uso. O plugin grava arquivos na própria pasta de armazenamento (ajustes, o registro de impressões, as impressoras encontradas) e, na pasta de dados compartilhada dos plugins do OrcaSlicer, só `<data>/kobracontrol/presence.json` (para o Spooler encontrá-lo), `<data>/kobracontrol/prints.json` (impressões terminadas para o histórico do Spooler) e, com o Spooler instalado, o preset escolhido para um slot no `matches.json` do Spooler. Ele lê a lista de estoque do Spooler quando o Spooler está instalado.

### Rede e certificado

O Kobra Control se conecta só à impressora e ao seu servidor Spoolman, se você configurar um. A impressora é acessada por HTTP na porta 18910 e por MQTT com TLS mútuo na porta 9883, no endereço que você definiu ou em um que o plugin encontrou na rede local e confirmou ser uma impressora Anycubic em modo LAN. A busca na rede envia consultas SSDP apenas para o grupo multicast local 239.255.255.250. O Kobra Control só fala com a nuvem da Anycubic se você ligar a Anycubic Cloud.

Use em uma rede em que você confia. A impressora entrega as credenciais MQTT a qualquer um na rede, e o certificado TLS dela é autoassinado e não é verificado, então a conexão só protege contra leitura passiva.

A impressora só aceita o certificado de cliente TLS que acompanha o Anycubic Slicer Next. Esse certificado é uma identidade de cliente compartilhada, igual em todas as cópias do Anycubic Slicer Next, e não um segredo de cada usuário; o plugin já vem com ele. Nem a chave desse certificado nem as credenciais MQTT são enviadas à página ou gravadas em logs.

Na aba, parar uma impressão, aquecer, fazer homing, desligar os motores, pular objetos, alimentar ou recolher filamento, iniciar uma secagem, imprimir um arquivo guardado e excluir arquivos sempre pedem confirmação. Os detalhes estão em [SECURITY.md](SECURITY.md) (em inglês).

## ❓ Perguntas frequentes

<details>
<summary>Preciso ter o Anycubic Slicer Next instalado?</summary>

Não. O certificado de cliente vem no plugin, então não há etapa de certificado. Se um firmware futuro deixar de aceitar a cópia incluída, **Procurar certificado** (em **Ajustes**, na opção avançada do certificado) troca essa cópia pela da sua instalação do Anycubic Slicer Next.
</details>

<details>
<summary>A impressão começou, mas nada se mexe por vários minutos. Travou?</summary>

Não. A impressora aquece, nivela e passa pelos slots do ACE antes da primeira camada. Em um teste isso levou cerca de 11 minutos para uma impressão de 5 minutos.
</details>

<details>
<summary>Posso continuar usando o Kobralink ou outra ponte Moonraker?</summary>

Pode. Deixe o seu perfil de impressora como está. A aba Kobra Control encontra a impressora e funciona sozinha, e Print, Send e a aba Device do OrcaSlicer continuam passando pela ponte. Quando o endereço do perfil é de uma ponte e não da impressora, a aba avisa em uma linha.
</details>

<details>
<summary>Por que o OrcaSlicer pede permissão para executar o ffmpeg?</summary>

Só quando o player embutido não consegue mostrar a câmera a aba Kobra Control usa o `ffmpeg` para transformar a transmissão da impressora em imagens. Quando ele inicia, o OrcaSlicer mostra o comando completo, com o endereço da transmissão, e pergunta. Ele pergunta de novo quando esse endereço muda, o que acontece quando a impressora reinicia. A câmera da aba Device não precisa do `ffmpeg`.

**O FFmpeg foi encontrado, mas não há imagem.** A seção Requisitos localiza o executável. A câmera verifica a compatibilidade do formato durante a reprodução. Para HTTP-FLV, use o player embutido em sistemas com suporte a H.264 ou selecione uma versão do FFmpeg com o demultiplexador FLV em **Ajustes > Câmera**. No Flatpak, o executável precisa estar disponível dentro da sandbox. Depois de trocar a versão, desligue a câmera e ligue de novo. Uma transmissão inválida também pode causar erro de leitura. Confira o endereço antes de trocar o FFmpeg.

Se outro programa ocupa a câmera e a transmissão da própria impressora fica sem imagem (`mjpg-streamer` do Rinkhals, go2rtc, um proxy HTTPS), coloque o endereço desse programa em **Ajustes > Câmera > URL da transmissão da câmera**, em cada impressora que precisar. Deixe em branco para usar a transmissão da impressora. O endereço da transmissão pode aparecer no pedido de permissão. Mantenha as credenciais em sigilo. Veja [Camera stream](docs/setup.md#camera-stream) (em inglês).
</details>

<details>
<summary>Nada conecta, ou aparece "No Anycubic printer answered the network search".</summary>

Confira se o modo LAN está ligado na impressora e se ela e o computador estão na mesma rede. Se a sua rede bloqueia multicast, digite o IP da impressora em **Ajustes > Endereço da impressora**.
</details>

<details>
<summary>"Something answers at … but it is not an Anycubic printer in LAN mode".</summary>

O endereço é de outro aparelho, muitas vezes uma ponte como o Kobralink, ou o modo LAN está desligado. Deixe **Ajustes > Endereço da impressora** em branco para a aba procurar, ou digite ali o IP da própria impressora.
</details>

<details>
<summary>Preciso ligar o "Use printer agents instead of print hosts" do OrcaSlicer?</summary>

Não, e recomendamos deixá-lo desligado. Imprimir e Enviar passam pela preparação de impressão Kobra e pela ponte de envio, e a aba Device do OrcaSlicer mostra a página do Kobra Control. Ligue só se quiser o diálogo Print e a aba Device do próprio OrcaSlicer para a impressora: marque em **Preferences > Developer > Experimental Features**, reinicie o OrcaSlicer e defina **Printer Agent** como `kobracontrol` numa cópia do seu perfil de impressora Anycubic.
</details>

<details>
<summary>"Could not connect to OctoPrint" ao imprimir na impressora.</summary>

A impressora não tem servidor OctoPrint, então uma impressora física do tipo OctoPrint apontada para o endereço da própria impressora não a alcança. Dois caminhos:

- **Deixar o Kobra Control configurar** (recomendado). Apague **Hostname, IP or URL** nessa impressora física. O Kobra Control então aponta o perfil para a ponte de envio dele e adiciona Kobra print setup ao perfil de processo; salve os dois perfis.
- **Apontar para o Kobra Control à mão.** Na aba Kobra Control abra **Ajustes > Ponte de envio** e copie os dois valores que ela mostra (cada um tem um botão **Copiar**) para a impressora física: **Hostname, IP or URL** `127.0.0.1:8765` (não o IP da impressora) e **API Key / Password** a chave da ponte ou, com várias impressoras salvas, a chave da impressora desse perfil. Clique em **Test**. Adicione **Kobra print setup** em Processo > Outros > **Slicing Pipeline Plugin** para que Enviar e imprimir comece com os seus slots; sem isso, Enviar e imprimir espera na aba Kobra Control até você clicar em **Iniciar impressão**.

O Painel avisa, com um botão para a ponte de envio, quando o perfil de impressora Anycubic selecionado envia para o OctoPrint.
</details>

<details>
<summary>Um carretel pode usar o meu próprio perfil de filamento ajustado?</summary>

Sim, pela sincronização do AMS do OrcaSlicer. No Spoolman, adicione um campo extra de texto com a chave `orca_filament_preset` em carretéis ou filamentos (**Settings > Extra fields**) e escreva nele o nome do seu perfil; o valor do carretel vale mais que o do filamento. Precisa ser um perfil seu e compatível com a impressora. A sincronização só carrega um perfil independente (que não herda de nenhum, como uma cópia desvinculada); um perfil criado com **Salvar como** herda do pai e a sincronização carregaria o pai, então o slot fica com o perfil de sempre. Um nome não encontrado mostra um aviso uma vez. Detalhes em [docs/setup.md](docs/setup.md#8-use-your-own-filament-preset-for-a-spool-optional).
</details>

<details>
<summary>O Kobra Control age como uma versão antiga, ou a janela Plugins do OrcaSlicer mostra ele mais de uma vez.</summary>

Há mais de uma cópia do Kobra Control instalada, e o OrcaSlicer roda só uma delas, talvez uma antiga. Isso acontece depois de instalar por arquivo e também assinar no Orca Cloud, ou depois de instalar um segundo download que o navegador salvou como `kobracontrol_any (1).whl`. **Settings > General > Requirements** na aba do Kobra Control mostra cada outra cópia, com onde está instalada e a versão. Fique com uma: na janela **Plugins** do OrcaSlicer, remova as outras e reinicie o OrcaSlicer. Para atualizar uma instalação por arquivo, instale o novo `kobracontrol_any.whl` com o mesmo nome de arquivo, para que ele substitua a cópia antiga.
</details>

<details>
<summary>Onde ficam os logs do Kobra Control? O que mando num relato de problema?</summary>

Aperte **Settings > General > Save diagnostics**. Ele grava um arquivo de texto numa pasta `diagnostics` dentro da pasta de armazenamento do próprio plugin, mostra o caminho completo e tem **Open folder**. O arquivo traz as versões, como a impressora é alcançada, as últimas linhas de log e mais, com senhas, tokens, endereços de e-mail, endereços IP e MAC, os nomes de host em links e em valores `host=`, números de série e outros ids longos ocultos (nomes de arquivo e de impressora ficam; leia antes de publicar). Anexe esse arquivo ao relato. Não há um arquivo de log separado do Kobra Control para procurar, e não precisa de Python.
</details>

<details>
<summary>Dá para baixar os vídeos de time-lapse?</summary>

Ainda não. Não se conhece um jeito de a impressora entregar um vídeo pela rede local, então a aba só lista e exclui.
</details>

## 🌍 Idiomas

Inglês, português do Brasil, espanhol, alemão, chinês simplificado, polonês e russo. A aba segue o idioma do OrcaSlicer, e **Ajustes > Idioma** muda isso.

## 🧩 Mais plugins do bloodf

| | Plugin | O que faz | |
|:-:|---|---|---|
| <img src="https://raw.githubusercontent.com/bloodf/orca_organizer/main/assets/orca-cloud/orca_organizer-tile.png" alt="Ícone do Organizer" width="40"> | 🧩 [Organizer](https://github.com/bloodf/orca_organizer) | Organize as peças pelo contorno real e encha a mesa com mais cópias. | [Instalar](https://cloud.orcaslicer.com/p/5bf381fd42d4) |
| <img src="https://raw.githubusercontent.com/bloodf/embedder/main/assets/orca-cloud/embedder-tile.png" alt="Ícone do Embedder" width="40"> | 🧲 [Embedder](https://github.com/bloodf/embedder) | Bolsos para ímãs e NFC, com a pausa na camada certa. | [Instalar](https://cloud.orcaslicer.com/p/58222d4f9e52) |
| <img src="https://raw.githubusercontent.com/bloodf/orca_print_calculator/main/assets/orca-cloud/orca_print_calculator-tile.png" alt="Ícone do Print Calculator" width="40"> | 💰 [Print Calculator](https://github.com/bloodf/orca_print_calculator) | Preço de cada mesa: filamento, energia, mão de obra, taxas e margem. | [Instalar](https://cloud.orcaslicer.com/p/521c07cf6de2) |
| <img src="https://raw.githubusercontent.com/bloodf/spooler/main/assets/orca-cloud/spooler-tile.png" alt="Ícone do Spooler" width="40"> | 🧵 [Spooler](https://github.com/bloodf/spooler) | Seu estoque do Spoolman dentro do OrcaSlicer, com o que resta em cada bobina. | [Instalar](https://cloud.orcaslicer.com/p/50c35dcbd6f3) |
| <img src="assets/orca-cloud/kobracontrol-tile.png" alt="Ícone do Kobra Control" width="40"> | 🟣 **Kobra Control** · você está aqui | Controle a Anycubic Kobra X pelo OrcaSlicer na sua rede. | |
| <img src="https://raw.githubusercontent.com/bloodf/u1control/main/assets/orca-cloud/u1control-tile.png" alt="Ícone do U1 Control" width="40"> | 🔵 [U1 Control](https://github.com/bloodf/u1control) | Controle a Snapmaker U1 pelo OrcaSlicer: cabeças, câmera, arquivos. | [Instalar](https://cloud.orcaslicer.com/p/55b8c347d443) |
| <img src="https://raw.githubusercontent.com/bloodf/flashforgecontrol/main/assets/orca-cloud/flashforgecontrol-tile.png" alt="Ícone do Flashforge Control" width="40"> | 🟠 [Flashforge Control](https://github.com/bloodf/flashforgecontrol) | Acompanhe impressões, temperaturas e filamentos de uma Flashforge pela rede local. | [Código](https://github.com/bloodf/flashforgecontrol/tree/main) |
| <img src="https://raw.githubusercontent.com/bloodf/crealitycontrol/main/assets/orca-cloud/crealitycontrol-tile.png" alt="Ícone do Creality Control" width="40"> | 🟢 [Creality Control](https://github.com/bloodf/crealitycontrol) | Acompanhe impressões na Creality e confira o CFS em firmwares compatíveis. | [Código](https://github.com/bloodf/crealitycontrol/tree/main) |

Cada plugin funciona sozinho. Flashforge Control e Creality Control estão disponíveis como código-fonte.

## 🤝 Contribuir

Relatos de problemas, logs e pull requests são bem-vindos. Comece pelo [CONTRIBUTING.md](CONTRIBUTING.md). A documentação para desenvolvedores fica em [docs/](docs/) e está em inglês: [configuração](docs/setup.md), [arquitetura](docs/architecture.md), [protocolo](docs/protocol.md), [publicação](docs/release.md) e a [descrição do Orca Cloud](docs/orca-cloud-description.md). Veja também o [histórico de mudanças](CHANGELOG.md), as [notas de segurança](SECURITY.md) e o [NOTICE.md](NOTICE.md), com os créditos dos projetos de onde o código do protocolo foi portado.

## 📄 Licença

GPL-3.0-only. Veja o [LICENSE](LICENSE).

Ao redistribuir código, preserve os avisos exigidos pela licença. Identifique e date as alterações e forneça o código-fonte correspondente quando exigido. Isso também vale para adaptações com IA. Se a ideia inspirou um trabalho independente, agradeço o crédito “Inspirado no [Kobra Control](https://github.com/bloodf/kobracontrol), de bloodf”. O crédito por inspiração é voluntário. Veja [AGENTS.md](AGENTS.md).

<p align="center"><sub>by bloodf</sub></p>
