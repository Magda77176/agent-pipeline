"""
Pub/Sub — Communication asynchrone agent-to-agent.

Comment ça marche :
1. Agent A publie un message sur le topic "agent-messages"
2. Pub/Sub stocke le message (même si Agent B est down)
3. Agent B écoute sa subscription et traite le message quand il peut
4. Agent B "ack" le message → Pub/Sub le supprime

Avantages vs HTTP direct :
- Découplé : si l'agent destination est down, le message attend
- Retry automatique : si le traitement échoue, le message est re-livré
- Scalable : plusieurs instances du même agent peuvent consommer en parallèle

C'est ce que L'Oréal demande : "Concevoir des modèles de communication agent-to-agent 
(basés sur les événements et/ou RPC)"
"""

import json
import os
from google.cloud import pubsub_v1
from shared.schemas import AgentMessage
from shared.tracing import get_logger

PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "jarvis-v2-488311")
TOPIC_NAME = "agent-messages"

logger = get_logger("pubsub")


# ============================================================
# PUBLIER un message (côté émetteur)
# ============================================================

def publish_message(message: AgentMessage) -> str:
    """
    Publie un message sur le topic Pub/Sub.
    
    Usage :
        msg = AgentMessage(from_agent="orchestrator", to_agent="enrichment", ...)
        msg_id = publish_message(msg)
    
    Le message est sérialisé en JSON et envoyé.
    Pub/Sub ajoute des attributs pour le filtrage.
    """
    publisher = pubsub_v1.PublisherClient()
    topic_path = publisher.topic_path(PROJECT_ID, TOPIC_NAME)
    
    # Sérialiser le message
    data = json.dumps(message.model_dump(mode="json")).encode("utf-8")
    
    # Les attributs permettent de filtrer côté subscription
    # Ex: enrichment-sub ne reçoit que les messages où to_agent = "enrichment"
    future = publisher.publish(
        topic_path,
        data=data,
        from_agent=message.from_agent,
        to_agent=message.to_agent,
        action=message.action,
    )
    
    msg_id = future.result()
    logger.info(f"📨 Message publié: {message.from_agent} → {message.to_agent} ({message.action}) [ID: {msg_id}]")
    return msg_id


# ============================================================
# CONSOMMER des messages (côté récepteur)
# ============================================================

def create_subscriber(subscription_name: str, callback):
    """
    Crée un subscriber qui écoute une subscription Pub/Sub.
    
    Le callback est appelé pour chaque message reçu.
    Il doit :
    1. Traiter le message
    2. Appeler message.ack() si OK
    3. Appeler message.nack() si erreur (le message sera re-livré)
    
    Usage :
        def handle_message(pubsub_message):
            data = json.loads(pubsub_message.data.decode())
            agent_msg = AgentMessage(**data)
            # ... traiter ...
            pubsub_message.ack()
        
        subscriber = create_subscriber("enrichment-sub", handle_message)
        subscriber.result()  # Bloque et écoute
    """
    subscriber = pubsub_v1.SubscriberClient()
    subscription_path = subscriber.subscription_path(PROJECT_ID, subscription_name)
    
    streaming_pull = subscriber.subscribe(subscription_path, callback=callback)
    logger.info(f"👂 Écoute sur {subscription_name}...")
    
    return streaming_pull


# ============================================================
# Worker prêt à l'emploi
# ============================================================

def start_worker(subscription_name: str, agent_url: str, endpoint: str):
    """
    Démarre un worker qui :
    1. Écoute les messages Pub/Sub
    2. Les transmet à l'agent local via HTTP
    3. Ack si l'agent répond 200, nack sinon
    
    C'est le bridge entre Pub/Sub (async) et les agents FastAPI (sync).
    """
    import httpx
    
    def callback(message):
        try:
            data = json.loads(message.data.decode("utf-8"))
            agent_msg = AgentMessage(**data)
            
            logger.info(f"📬 Message reçu: {agent_msg.from_agent} → {agent_msg.to_agent} ({agent_msg.action})")
            
            # Transmettre au bon agent via HTTP
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    f"{agent_url}{endpoint}",
                    json=agent_msg.lead.model_dump(mode="json")
                )
                
                if resp.status_code == 200:
                    logger.info(f"  ✅ Traité avec succès")
                    message.ack()  # OK → supprimer le message
                else:
                    logger.warning(f"  ⚠️ Agent a répondu {resp.status_code}")
                    message.nack()  # Erreur → re-livrer plus tard
                    
        except Exception as e:
            logger.error(f"  ❌ Erreur traitement: {e}")
            message.nack()  # Erreur → re-livrer
    
    streaming_pull = create_subscriber(subscription_name, callback)
    
    try:
        streaming_pull.result()
    except KeyboardInterrupt:
        streaming_pull.cancel()
        logger.info("Worker arrêté")
