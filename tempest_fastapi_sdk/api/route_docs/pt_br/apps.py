"""Brazilian Portuguese (``pt-BR``) OpenAPI text of the feature routers.

Mirrors :mod:`tempest_fastapi_sdk.api.route_docs.en_us.apps` key by key.
An English entry left ``None`` falls back to the endpoint name and
docstring, which are English, so every entry here sets both fields.
"""

from __future__ import annotations

from tempest_fastapi_sdk.api.route_docs.doc import RouteDoc

APPS_ROUTES: dict[str, RouteDoc] = {
    "chat.start_conversation": RouteDoc(
        summary="Iniciar uma conversa",
        description=(
            "Cria uma conversa com os participantes informados; quem chama "
            "entra automaticamente como participante."
        ),
    ),
    "chat.list_conversations": RouteDoc(
        summary="Listar as conversas de quem chama",
        description=(
            "Lista as conversas de quem chama, as fixadas primeiro e "
            "depois as mais recentes, cada uma com o próprio "
            "``unread_count``. As arquivadas só entram com "
            "``include_archived=true``. Responde ``200`` com a lista vazia "
            "quando não há nenhuma."
        ),
    ),
    "chat.get_conversation": RouteDoc(
        summary="Obter uma conversa",
        description=(
            "Devolve uma conversa com os participantes. Responde **403** "
            "quando quem chama não participa dela."
        ),
    ),
    "chat.update_conversation": RouteDoc(
        summary="Editar o título ou a descrição de um grupo",
        description=(
            "Altera o título ou a descrição de um grupo. Responde **403** "
            "quando quem chama não é admin nem dono."
        ),
    ),
    "chat.set_preferences": RouteDoc(
        summary="Fixar, arquivar ou silenciar uma conversa",
        description=(
            "Fixa, arquiva ou silencia a conversa só para quem chama — os "
            "outros participantes não veem a mudança. Responde **403** "
            "quando quem chama não participa dela."
        ),
    ),
    "chat.add_participants": RouteDoc(
        summary="Adicionar membros a um grupo",
        description=(
            "Adiciona os ``participant_ids`` do corpo ao grupo; os outros "
            "campos são ignorados aqui. Com ``share_history=true``, quem "
            "entra recebe o histórico anterior. Responde **403** quando "
            "quem chama não é admin nem dono."
        ),
    ),
    "chat.remove_participant": RouteDoc(
        summary="Remover um membro de um grupo",
        description=(
            "Remove um participante do grupo. Responde **403** quando quem "
            "chama não é admin nem dono."
        ),
    ),
    "chat.leave_conversation": RouteDoc(
        summary="Sair de uma conversa",
        description=(
            "Remove quem chama da conversa. Responde **403** quando quem "
            "chama não participa dela."
        ),
    ),
    "chat.mark_read": RouteDoc(
        summary="Marcar a conversa como lida",
        description=(
            "Avança a marca de leitura de quem chama até a mensagem "
            "informada. Responde **403** quando quem chama não participa "
            "da conversa."
        ),
    ),
    "chat.post_message": RouteDoc(
        summary="Enviar uma mensagem",
        description=(
            "Grava uma mensagem na conversa, com quem chama como "
            "remetente. Responde **403** quando quem chama não participa "
            "dela."
        ),
    ),
    "chat.list_messages": RouteDoc(
        summary="Paginar o histórico de mensagens",
        description=(
            "Pagina o histórico da conversa, da mensagem mais antiga para "
            "a mais nova. ``page_size`` acima do máximo do router responde "
            "**422**; ``with_receipts=true`` anexa as contagens de entrega "
            "e leitura. Responde **403** quando quem chama não participa "
            "da conversa."
        ),
    ),
    "chat.edit_message": RouteDoc(
        summary="Editar uma mensagem enviada",
        description=(
            "Troca o texto de uma mensagem. Responde **403** quando quem "
            "chama não é o remetente."
        ),
    ),
    "chat.revoke_message": RouteDoc(
        summary="Apagar uma mensagem para todos",
        description=(
            "Apaga a mensagem para todos os participantes e deixa no lugar "
            "um registro de mensagem apagada, que é o que a resposta "
            "devolve. Responde **403** quando quem chama não é o "
            "remetente."
        ),
    ),
    "chat.react": RouteDoc(
        summary="Reagir a uma mensagem",
        description=(
            "Registra a reação de quem chama, substituindo a anterior, e "
            "devolve a mensagem com as reações recalculadas."
        ),
    ),
    "chat.unreact": RouteDoc(
        summary="Remover a reação de uma mensagem",
        description=(
            "Remove a reação de quem chama e devolve a mensagem com as "
            "reações recalculadas."
        ),
    ),
    "chat.forward_message": RouteDoc(
        summary="Encaminhar uma mensagem",
        description=(
            "Encaminha a mensagem para outras conversas e devolve uma "
            "mensagem por destino. Responde **403** quando quem chama não "
            "participa de alguma das conversas de destino."
        ),
    ),
    "chat.stream_messages": RouteDoc(
        summary="Acompanhar as mensagens novas por SSE",
        description=(
            "Abre um ``text/event-stream`` com as mensagens novas da "
            "conversa. O stream não segura sessão de banco enquanto está "
            "aberto, e termina quando quem chama deixa de participar da "
            "conversa.\n\n"
            "Responde **403** quando quem chama não participa da conversa "
            "e **404** quando o tempo real não está habilitado."
        ),
    ),
    "hostbridge.host_info": RouteDoc(
        summary="Informações do host",
        description=(
            "Informa o nome do host, o usuário, a versão do sistema "
            "operacional e o uptime."
        ),
    ),
    "hostbridge.read_file": RouteDoc(
        summary="Ler um arquivo de texto do host",
        description=(
            "Lê um arquivo de texto do host no ``encoding`` informado "
            "(``utf-8`` por padrão)."
        ),
    ),
    "hostbridge.list_dir": RouteDoc(
        summary="Listar um diretório do host",
        description="Lista o conteúdo de um diretório do host.",
    ),
    "hostbridge.read_pdf": RouteDoc(
        summary="Ler um PDF do host",
        description=(
            "Lê um PDF do host, página por página, com o ``extractor`` "
            "escolhido; ``password`` abre um PDF protegido."
        ),
    ),
    "hostbridge.pick_file": RouteDoc(
        summary="Escolher um arquivo no seletor nativo do host",
        description=(
            "Abre o seletor de arquivos nativo do host e devolve o que foi escolhido."
        ),
    ),
    "hostbridge.run_command": RouteDoc(
        summary="Executar um comando no host",
        description=("Executa um comando no host e devolve tudo o que ele produziu."),
    ),
    "hostbridge.write_file": RouteDoc(
        summary="Escrever um arquivo no host",
        description="Escreve texto num arquivo do host.",
    ),
    "hostbridge.delete_file": RouteDoc(
        summary="Apagar um arquivo do host",
        description=(
            "Apaga um arquivo, ou um diretório vazio, do host. Com "
            "``missing_ok=true``, um caminho que não existe não é erro."
        ),
    ),
    "hostbridge.shutdown": RouteDoc(
        summary="Agendar o desligamento do host",
        description="Agenda o desligamento do host.",
    ),
    "hostbridge.restart": RouteDoc(
        summary="Agendar a reinicialização do host",
        description="Agenda a reinicialização do host.",
    ),
    "hostbridge.abort_shutdown": RouteDoc(
        summary="Cancelar o desligamento agendado",
        description=(
            "Cancela um desligamento ou uma reinicialização que ainda não aconteceu."
        ),
    ),
    "hostbridge.lock": RouteDoc(
        summary="Bloquear a sessão do host",
        description="Bloqueia a sessão ativa do host.",
    ),
    "hostbridge.logoff": RouteDoc(
        summary="Encerrar a sessão do usuário do host",
        description="Faz o logoff do usuário ativo do host.",
    ),
    "htmx.htmx_js": RouteDoc(
        summary="Servir o HTMX embutido",
        description=(
            "Serve a cópia do HTMX que vem dentro do pacote, como "
            "``application/javascript``, sem depender de CDN."
        ),
    ),
    "htmx.confirm_js": RouteDoc(
        summary="Servir o script do data-confirm",
        description=(
            "Serve o listener que vem dentro do pacote por trás do "
            "atributo ``data-confirm``, como ``application/javascript``."
        ),
    ),
    "mercado_pago.receive_mercado_pago_webhook": RouteDoc(
        summary="Receber um webhook do Mercado Pago",
        description=(
            "Confere a assinatura ``x-signature``, relê a order pelo "
            "``data.id`` assinado e entrega ao ``on_delivery``. Responde "
            "``200`` quando o handler termina, **401** quando a assinatura "
            "não confere e ``500`` quando o handler levanta."
        ),
    ),
    "mercado_pago.list_simulated_orders": RouteDoc(
        summary="Listar as orders do simulador",
        description=(
            "Só em desenvolvimento. Devolve todas as orders do simulador "
            "(em memória ou o ``fake-api`` de ``simulation_url``), da mais "
            "antiga para a mais nova."
        ),
    ),
    "mercado_pago.get_simulated_order": RouteDoc(
        summary="Ler uma order do simulador",
        description=(
            "Só em desenvolvimento. ``order_id`` aceita o id ``ORD…`` ou o "
            "``external_reference`` enviado na criação (a order mais recente "
            "vence). Devolve a order como ``GET /v1/orders/{id}`` "
            "responderia; **404** se ela não existe."
        ),
    ),
    "mercado_pago.simulate_order_transition": RouteDoc(
        summary="Simular pagamento, cancelamento ou estorno de uma order",
        description=(
            "Só em desenvolvimento. ``order_id`` aceita o id ``ORD…`` ou o "
            "``external_reference`` enviado na criação. Aplica a transição "
            "na order do simulador e entrega o webhook assinado à rota de "
            "webhook do próprio serviço. Responde a order e o status da "
            "entrega; **404** para order desconhecida, **409** para "
            "transição que o estado não permite, **502** quando o "
            "``fake-api`` não responde."
        ),
    ),
    "mercado_pago.withdraw_wallet": RouteDoc(
        summary="Sacar todo o saldo para a chave Pix",
        description=(
            "Debita todo o saldo disponível de quem chama e pede o Pix para "
            "a chave cadastrada no perfil. Sem corpo: a carteira fica "
            "zerada. **409** sem saldo disponível."
        ),
    ),
    "revenuecat.receive_revenuecat_webhook": RouteDoc(
        summary="Receber um webhook da RevenueCat",
        description=(
            "Autentica a entrega, grava o evento na inbox e responde "
            "``200``. Um ``event.id`` repetido não grava nada e também "
            "responde ``200``; ``recorded`` diz se a entrega era nova. O "
            "processamento acontece depois, fora desta rota."
        ),
    ),
    "notifications.list_notifications": RouteDoc(
        summary="Paginar as notificações",
        description=(
            "Pagina as notificações de quem chama, da mais nova para a mais "
            "antiga. ``unread=true`` traz só as não lidas e ``unread=false`` "
            "só as lidas. ``unread`` na resposta é o total de não lidas da "
            "caixa inteira."
        ),
    ),
    "notifications.get_unread_count": RouteDoc(
        summary="Contar as notificações não lidas",
        description=("Devolve só o número de não lidas de quem chama."),
    ),
    "notifications.mark_read": RouteDoc(
        summary="Marcar uma notificação como lida",
        description=(
            "Marca a notificação de quem chama como lida. Repetir a chamada "
            "mantém o primeiro horário de leitura. **404** quando ela não "
            "existe ou é de outra pessoa."
        ),
    ),
    "notifications.mark_all_read": RouteDoc(
        summary="Marcar todas como lidas",
        description=("Marca como lidas todas as notificações de quem chama."),
    ),
    "notifications.acknowledge": RouteDoc(
        summary="Confirmar o recebimento de uma notificação",
        description=(
            "Chamada pelo app ou pelo service worker com a URL que veio na "
            "notificação. Não pede login: a assinatura da URL é a prova. "
            "Repetir a chamada mantém o primeiro horário. **403** para URL "
            "alterada, vencida ou de outro canal. **404** quando não há "
            "entrega registrada, inclusive se o registro ainda não foi "
            "gravado: tente de novo."
        ),
    ),
    "coupons.quote": RouteDoc(
        summary="Consultar um cupom",
        description=(
            "Diz o que o cupom faz com o preço, sem gastar o uso. A recusa "
            "de regra também responde **200**, com o motivo em "
            "``rejection`` e desconto zero. A consulta não reserva o cupom."
        ),
    ),
    "legal.accept": RouteDoc(
        summary="Aceitar um documento",
        description=(
            "Registra que quem chama aceitou a versão vigente. Mande em "
            "``version`` a versão que estava na tela: se saiu uma mais nova, "
            "a resposta é **409**. Repetir o aceite devolve o primeiro."
        ),
    ),
    "legal.get_document": RouteDoc(
        summary="Ler um documento legal",
        description=(
            "Devolve a versão vigente, com o texto em Markdown e o SHA-256 "
            "dele. Rota pública. **404** para um tipo que não existe."
        ),
    ),
    "legal.get_status": RouteDoc(
        summary="Consultar os aceites pendentes",
        description=(
            "Diz, por documento, a versão vigente e a última que quem chama "
            "aceitou. Uma versão nova volta o documento a pendente."
        ),
    ),
    "reviews.add_comment": RouteDoc(
        summary="Comentar num alvo",
        description=(
            "Publica um comentário no alvo, com quem chama como autor. "
            "``parent_id`` transforma o comentário em resposta."
        ),
    ),
    "reviews.list_comments": RouteDoc(
        summary="Paginar os comentários de um alvo",
        description=("Pagina os comentários do alvo, do mais antigo para o mais novo."),
    ),
    "reviews.rate": RouteDoc(
        summary="Avaliar um alvo",
        description=(
            "Grava a nota de 0 a 5 estrelas de quem chama para o alvo, "
            "criando ou substituindo a anterior."
        ),
    ),
    "reviews.aggregate": RouteDoc(
        summary="Obter o resumo das avaliações de um alvo",
        description=(
            "Devolve a média, o total e a distribuição por estrela das "
            "avaliações do alvo."
        ),
    ),
    "sync.delete_record": RouteDoc(
        summary="Excluir um registro",
        description=(
            "Marca o registro como excluído; o próximo pull entrega a "
            "exclusão aos outros aparelhos. Repetir não muda nada. **404** "
            "quando o registro não existe ou é de outra conta."
        ),
    ),
    "sync.get_changes": RouteDoc(
        summary="Buscar o que mudou",
        description=(
            "Devolve os registros de quem chama alterados depois de "
            "``since``, excluídos inclusive, paginados por cursor. Guarde "
            "``server_time`` e mande como ``since`` na próxima vez."
        ),
    ),
    "sync.get_record": RouteDoc(
        summary="Ler um registro",
        description=(
            "Devolve um registro de quem chama. **404** quando não existe, "
            "é de outra conta ou foi excluído."
        ),
    ),
    "sync.upsert": RouteDoc(
        summary="Enviar um registro",
        description=(
            "Cria ou substitui o registro com o ``id`` gerado no aparelho. "
            "Repetir não duplica, e um registro excluído volta. **404** "
            "quando o ``id`` é de outra conta."
        ),
    ),
    "wallet.get_balance": RouteDoc(
        summary="Consultar o saldo da carteira",
        description=("Devolve o saldo de quem chama, separado em retido e disponível."),
    ),
    "wallet.get_statement": RouteDoc(
        summary="Paginar o extrato da carteira",
        description=(
            "Pagina os lançamentos da carteira de quem chama, do mais "
            "novo para o mais antigo."
        ),
    ),
    "wallet.withdraw": RouteDoc(
        summary="Sacar o saldo para a chave Pix",
        description=(
            "Paga o saldo disponível de quem chama — ou só "
            "``amount_cents`` dele — para a chave Pix cadastrada, e "
            "devolve o débito com a resposta do provedor."
        ),
    ),
    "web_app.index": RouteDoc(
        summary="Servir o shell da aplicação",
        description=(
            "Serve o documento de entrada da aplicação (o ``index.html`` "
            "do build, ou o que o substitui), sempre com "
            "``Cache-Control: no-cache``."
        ),
    ),
    "web_app.asset": RouteDoc(
        summary="Servir um arquivo do build",
        description=(
            "Serve um arquivo do build. Um caminho que não aponta para um "
            "arquivo devolve o shell da aplicação, para o roteamento no "
            "cliente funcionar num refresh; com o fallback desligado, "
            "responde **404**."
        ),
    ),
    "zap.receive_zap": RouteDoc(
        summary="Receber um webhook do zap-api",
        description=(
            "Confere a assinatura da entrega e a entrega ao handler do "
            "evento: mensagem recebida ou atualização de status. Responde "
            "``200`` com o nome do ``event`` quando o handler termina, e "
            "**401** quando a assinatura não confere."
        ),
    ),
    "zap.receive_zap_inbox": RouteDoc(
        summary="Receber um webhook do zap-api com ZapInbox",
        description=(
            "Confere a assinatura da entrega, faz o claim idempotente de "
            "``message.received`` (agendando ``on_reply`` em background numa "
            "sessão independente quando aplicável) ou avança o status de "
            "entrega em ``message.{sent,delivered,read,failed}``. Responde "
            "``200`` com o desfecho e **401** quando a assinatura não confere."
        ),
    ),
}
"""Operation text of the feature routers, keyed ``<router>.<endpoint name>``."""

__all__: list[str] = ["APPS_ROUTES"]
