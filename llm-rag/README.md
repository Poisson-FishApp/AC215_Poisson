# RAG Pipeline for answering questions about recreational fishing regulations in the US

Adapted from https://github.com/dlops-io/llm-rag

## 0. Input Data

The input data comes from federal Title 50 documents and various regional websites. These documents are already downloaded as .txt files in /reg_data_input

### a) Title 50 Documents

The federal Title 50 documents are downloaded into the /regs_data_input/title50 directory with the /regs_data_input/title50download.py script. The script uses the eCFR API. Metadata for these documents is generated with the script at /regs_data_input/title50metadata.csv.

### b) Regional Regulations Documents

The regional regulations documents are downloaded into the /regs_data_input/regional_regulations directory with the /regs_data_input/regional_regs_download.py script. This script scrapes the text from pdfs or htmls linked in the "link" column of regs_data_input/regional_regulations.csv to retrieve the documents. These documents are not comprehensive and quality varies - many of the documents include tables and other irregular formatting that is difficult to parse and not well-suited for chunking later...

## 1. RAG Container

**Update `GCP_PROJECT` to your own project ID in `docker-shell.sh` and check the location of the secrets folder for docker-compose.yml.** Eventually we will make this one unified project

Run the container with 

```bash
sh docker-shell.sh --pipeline
```
to start the chunking, embedding, and loading pipeline.

If you do not want to automatically start the pipeline, just run

```bash
sh docker-shell.sh
```

Then, each step can be run individually with the steps below:

---



## Chunk Documents

***Step 1 of 5** — split each book into small, overlapping pieces of text. Smaller chunks retrieve more precisely, and the overlap keeps ideas from being cut in half at a boundary.*

```bash
python cli.py --chunk
```

This will:

- Read each text file in the `input-datasets/books` directory
- Split the text into chunks using the **recursive splitting**
- Save the chunks as JSONL files in the `outputs` directory

---


## Generate Embeddings

***Step 2 of 5** — turn every chunk into a numeric vector that captures its meaning, so chunks can be compared by similarity later.*

Generate embeddings for the text chunks:

```bash
python cli.py --embed
```

This will:

- Read the chunk files created in the previous section
- Use the **Gemini Enterprise Agent Platform** (formerly Vertex AI) text embeddings API to generate embeddings for each chunk
- Save the chunks with their embeddings as new JSONL files
- Use the `gemini-embedding-001` model to generate the embeddings

---



## Load Embeddings into Vector Database

***Step 3 of 5** — store the vectors and their metadata in ChromaDB so they can be searched. This is the one persistent piece: do it once and reuse it.*

Load the generated embeddings into ChromaDB:

```bash
python cli.py --load
```

This will:

- Create a new collection (or clears an existing one)
- Load the embeddings and associated metadata into the collection
- Write the data to `docker-volumes/chromadb`, which is bind-mounted into the ChromaDB container at `/data` (see `docker-compose.yml`). This makes the vector database **persistent** — it survives restarting or rebuilding the container, so you don't have to re-run the chunk → embed → load steps every time.


---



## Query the Vector Database

***Step 4 of 5** — retrieve the chunks most similar to a question. No LLM yet: this is the retrieval half of RAG, so you can see exactly what the model will be given.*

Test querying the vector database:

```bash
python cli.py --query
```

This will:

- Generate an embedding for a sample query - either enter your own or press enter to use the default: "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"
- Perform similarity searches in the vector database
- Apply various types of filters on the queries

---



## Chat with LLM

***Step 5 of 5** — the full RAG loop: retrieve relevant chunks, hand them to the LLM as context, and get an answer grounded in your documents.*

Chat with the LLM using the RAG system:

```bash
python cli.py --chat
```

This will:

Takes a sample query - either enter your own or press enter to use the default: "Do I need to release a largemouth bass that I caught from Lake Lanier in Georgia?"

- Retrieves relevant context from the vector database
- Sends the query and context to the LLM
- Displays the LLM's response


---



