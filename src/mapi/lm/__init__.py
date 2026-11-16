"""A LLM própria do Infinite: tokenizer BPE, transformer e treino, tudo feito aqui.

Nada vem de modelo pré-treinado: o tokenizer e os pesos nascem do corpus montado
no próprio PC (`corpus.py`) e o treino roda na GPU local (`train.py`).
"""

SIZES = {
    "mini": {"n_layer": 4, "n_head": 4, "n_embd": 256},
    "pequeno": {"n_layer": 6, "n_head": 6, "n_embd": 384},
    "medio": {"n_layer": 8, "n_head": 8, "n_embd": 512},
    "grande": {"n_layer": 12, "n_head": 12, "n_embd": 768},
}

# Chamada que o modelo aprende para pedidos que nenhuma ferramenta atende.
NONE = "nenhum"

CHECKPOINT = "model.pt"
TOKENIZER = "tokenizer.json"
FORMAT = "infinite-lm"
