import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))


def test_buffer_emits_on_period():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    sentences = []
    for token in ["Hello", " there", "."]:
        result = buf.push(token)
        if result:
            sentences.append(result)
    assert sentences == ["Hello there."]


def test_buffer_emits_on_question_mark():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    sentences = []
    for token in ["How", " are", " you", "?"]:
        result = buf.push(token)
        if result:
            sentences.append(result)
    assert sentences == ["How are you?"]


def test_buffer_emits_on_comma_after_8_words():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    tokens = ["one", " two", " three", " four", " five", " six", " seven", " eight", ","]
    sentences = []
    for token in tokens:
        result = buf.push(token)
        if result:
            sentences.append(result)
    assert len(sentences) == 1
    assert sentences[0].endswith(",")


def test_buffer_does_not_emit_on_comma_under_8_words():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    result = None
    for token in ["one", " two", ","]:
        result = buf.push(token)
    assert result is None


def test_flush_returns_remaining():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    buf.push("Hello")
    buf.push(" world")
    remaining = buf.flush()
    assert remaining == "Hello world"


def test_flush_returns_none_if_empty():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    assert buf.flush() is None


def test_multiple_sentences_in_sequence():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    sentences = []
    for token in ["Hello", ".", " How", " are", " you", "?"]:
        result = buf.push(token)
        if result:
            sentences.append(result)
    assert sentences == ["Hello.", " How are you?"]
