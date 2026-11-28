import os
from dotenv import load_dotenv
from crewai import Agent, Task, Crew, LLM
from crewai.tools import tool
from tools import find_candidates

load_dotenv()

llm = LLM(
    model=f"gemini/{os.getenv('MODEL_NAME', 'gemini-3.5-flash-lite')}",
    api_key=os.getenv("GEMINI_API_KEY"),
    timeout=60,
)


@tool("Check blood stock")
def check_blood_stock(blood_group: str, units: int, deadline_mins: int) -> str:
    """Checks every blood bank for compatible, unexpired stock that can be
    delivered in time. Returns each option with PASS/FAIL and a reason."""
    return str(find_candidates(blood_group, units, deadline_mins))


agent = Agent(
    role="Inventory Agent",
    goal="Find which blood banks can supply a blood request",
    backstory="You check blood bank stock using the tool and never guess.",
    tools=[check_blood_stock],
    llm=llm,
    verbose=True,
)

task = Task(
    description=("A hospital needs 8 units of O+ red blood cells within "
                 "30 minutes. Use the tool, then list which banks passed."),
    expected_output="A short list of the banks that passed and why.",
    agent=agent,
)

result = Crew(agents=[agent], tasks=[task]).kickoff()
print("\n=== FINAL ANSWER ===")
print(result)