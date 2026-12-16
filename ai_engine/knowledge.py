"""Local hybrid retrieval. Optional multilingual dense embeddings, no paid API."""
import json, re, math, time, threading, hashlib

def parse_chunk(raw):
    try: return json.loads(raw)
    except ValueError: return None
from collections import Counter

class KnowledgeIndex:
    def __init__(self):
        self.lock=threading.RLock(); self.signature=None; self.docs=[]; self.vectors=None; self.model=None

    def search(self, connect, endpoints, query, limit=8):
        import os
        with self.lock:
            with connect() as db:
                rows=db.execute('SELECT category,item_key,display_name,payload_json,updated_at FROM game_knowledge ORDER BY category,item_key').fetchall()
            signature=tuple((r[0],r[1],r[4],hashlib.blake2b(r[3].encode(),digest_size=8).digest()) for r in rows)
            if signature != self.signature:
                docs=[]
                for category,key,name,raw,updated in rows:
                    # Split long records, retain the title and provenance on every chunk.
                    for pos in range(0,len(raw),1800):
                        chunk=raw[max(0,pos-150):pos+1800]
                        docs.append((category,key,name,chunk,updated))
                vectors=None
                if os.getenv('RAG_EMBEDDINGS','0')=='1' and docs:
                    try:
                        if self.model is None:
                            from sentence_transformers import SentenceTransformer
                            self.model=SentenceTransformer('intfloat/multilingual-e5-small',device='cpu')
                        vectors=self.model.encode(['passage: '+d[2]+' '+d[3] for d in docs],normalize_embeddings=True,batch_size=16,show_progress_bar=False)
                    except Exception:
                        import logging
                        logging.getLogger(__name__).warning('Dense RAG unavailable; lexical fallback')
                self.docs,self.vectors,self.signature=docs,vectors,signature
            words=set(re.findall(r'\w{2,}',query.casefold()))
            if not words: return []
            dense=None
            if self.vectors is not None:
                try:
                    dense=self.vectors @ self.model.encode('query: '+query,normalize_embeddings=True)
                except Exception:
                    dense=None
            ranked=[]
            for i,d in enumerate(self.docs):
                name=d[2].casefold(); terms=Counter(re.findall(r'\w{2,}',(name+' '+d[3]).casefold()))
                lexical=sum(1+math.log(terms[w]) for w in words if terms[w])+3*sum(w in name for w in words)
                semantic=float(dense[i]) if dense is not None else 0
                if lexical or semantic>=.80:
                    ranked.append((lexical+max(0,semantic-.65)*8,i))
            ranked.sort(reverse=True)
            return [{'category':d[0],'id':d[1],'name':d[2],'excerpt':d[3],'data':parse_chunk(d[3]),'updated_at':d[4],'stale':time.time()-d[4]>86400,'source':endpoints.get(d[0]),'retrieval':'hybrid' if dense is not None else 'lexical'} for _,i in ranked[:max(1,min(8,limit))] for d in [self.docs[i]]]

INDEX=KnowledgeIndex()
