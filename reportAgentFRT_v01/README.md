# MARS V2 - Multi-Agent Reporting System

A sophisticated multi-agent system that generates comprehensive reports through conversational AI. MARS uses specialized agents to scope, structure, generate, and visualize reports based on database data.

## Architecture

### Frontend
- **Framework**: Next.js 15 with React 19 and TypeScript
- **Styling**: Tailwind CSS with custom yellow/black theme
- **UI Components**: Radix UI primitives
- **Features**: Real-time chat interface, ChatGPT-style input

### Backend
- **Framework**: FastAPI with Python
- **Agents**:
  - **Scoping Agent**: Manages conversation and refinement of report structure
  - **Structure Agent**: Generates initial report structures
  - **Reporting Agent**: Populates content and executes queries
  - **Charting Agent**: Creates visualizations and charts
- **Communication**: REST API + WebSocket support

## Workflow

1. **Initial Scoping**: User describes their report needs to the Scoping Agent
2. **Structure Generation**: System generates an initial report structure
3. **Refinement**: User can:
   - Add database tables
   - Modify sections/subsections
   - Make structural changes
   - Finalize structure
4. **Confirmation**: User reviews and confirms the final structure
5. **Generation**: Reporting and Charting agents generate the complete report
6. **Delivery**: Final DOCX report with content, data, and visualizations

## Setup

### Prerequisites
- Python 3.9+
- Node.js 18+
- Azure OpenAI API credentials

### Backend Setup

1. Install Python dependencies:
```bash
# Install main project dependencies
pip install -r requirements.txt

# Install backend API dependencies
pip install -r backend/requirements.txt
```

2. Configure environment variables in `.env`:
```env
AZURE_OPENAI_ENDPOINT=your_endpoint
AZURE_OPENAI_API_KEY=your_key
AZURE_OPENAI_API_VERSION=your_version
AZURE_OPENAI_DEPLOYMENT_NAME=your_deployment
```

3. Run the backend server:
```bash
cd /path/to/mars-v2
python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

The API will be available at:
- REST API: `http://localhost:8000/api`
- API Docs: `http://localhost:8000/docs`
- WebSocket: `ws://localhost:8000/api/ws/{chat_id}`

### Frontend Setup

1. Install dependencies:
```bash
cd mars-frontend
npm install
```

2. Configure environment (`.env.local`):
```env
NEXT_PUBLIC_API_URL=http://localhost:8000/api
```

3. Run the development server:
```bash
npm run dev
```

The frontend will be available at `http://localhost:3000`

## Project Structure

```
mars-v2/
├── src/
│   ├── agents/           # Agent implementations
│   │   ├── scoping_agent.py
│   │   ├── structure_agent.py
│   │   ├── reporting_agent.py
│   │   └── charting_agent.py
│   └── tools/            # Agent tools
│       ├── tools.py
│       └── charting_tools.py
├── backend/
│   ├── api/              # FastAPI routes
│   │   └── routes.py
│   ├── models/           # Pydantic schemas
│   │   └── schemas.py
│   ├── services/         # Business logic
│   │   └── orchestrator.py
│   └── main.py           # FastAPI app
├── mars-frontend/
│   ├── app/              # Next.js pages
│   │   ├── page.tsx
│   │   └── globals.css
│   ├── components/       # React components
│   │   ├── ChatMessage.tsx
│   │   ├── ChatInput.tsx
│   │   ├── EmptyState.tsx
│   │   ├── Sidebar.tsx
│   │   └── ui/           # UI primitives
│   └── lib/              # Utilities
│       └── api.ts        # API client
└── tests/                # Test files

```

## API Endpoints

### REST API

- `GET /api/chats` - Get all chats
- `GET /api/chats/{chat_id}` - Get specific chat
- `POST /api/chats` - Create new chat
- `DELETE /api/chats/{chat_id}` - Delete chat
- `POST /api/messages` - Send message and get AI response

### WebSocket

- `WS /api/ws/{chat_id}` - Real-time chat connection

## Usage Example

1. Start both backend and frontend servers
2. Open `http://localhost:3000` in your browser
3. Enter your report requirements:
   ```
   Create a sales performance report for Q4 2024 including
   revenue trends, top products, and regional analysis
   ```
4. Review the generated structure
5. Choose refinement options:
   - `1` - Add database tables
   - `2` - Modify sections
   - `3` - Structural changes
   - `4` - Finalize
6. Confirm structure when satisfied
7. Wait for report generation
8. Download your completed report

## Features

- ✅ Conversational report scoping
- ✅ Interactive structure refinement
- ✅ Multi-agent orchestration
- ✅ Real-time chat interface
- ✅ Database integration
- ✅ Automatic chart generation
- ✅ DOCX report output
- ✅ Yellow/black themed UI
- ✅ Dark mode support

## Development

### Testing Backend
```bash
pytest tests/
```

### Building Frontend
```bash
cd mars-frontend
npm run build
```

### API Documentation
Visit `http://localhost:8000/docs` for interactive API documentation (Swagger UI)

## Technologies

**Frontend:**
- Next.js 15
- React 19
- TypeScript
- Tailwind CSS
- Radix UI
- Lucide Icons

**Backend:**
- FastAPI
- Uvicorn
- Pydantic
- LangChain
- Azure OpenAI
- Python-docx
- Plotly
- Pandas

## License

ISC