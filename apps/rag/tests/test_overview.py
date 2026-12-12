from rag.retrieve.overview import is_overview_question


def test_overview_questions_detected():
    for q in ["What is this document about?", "Summarize this document", "Give me an overview",
              "What are the key points?", "tl;dr", "What does the contract cover?"]:
        assert is_overview_question(q), q


def test_specific_questions_are_not_overview():
    for q in ["What is the effective date?", "Which law governs this agreement?",
              "How much does the Premium plan cost?", "What happens if I breach the agreement?"]:
        assert not is_overview_question(q), q
