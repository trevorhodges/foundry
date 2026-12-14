from foundry.extract.structured import Flight, find_key, json_ld, ld_of_type


def test_flight_rows_text_rows_are_byte_counted():
    text_row = "Café\nline two"  # é is 2 bytes; the row has a newline inside
    length = format(len(text_row.encode()), "x")
    flight = Flight.from_text(
        f':HL["/style.css","style"]\n1:T{length},{text_row}2:{{"a":"$1"}}\n'
    )
    assert flight.warnings == []
    assert flight.row("1") == text_row
    assert flight.deref(flight.row("2")["a"]) == text_row


def test_flight_from_html_joins_pushed_chunks():
    html = (
        '<script>self.__next_f.push([1,"0:{\\"x\\":"])</script>'
        '<script>self.__next_f.push([1,"1}\\n"])</script>'
    )
    assert Flight.from_html(html).row("0") == {"x": 1}


def test_deref_paths_escapes_and_undefined():
    flight = Flight.from_text('a:["$","div",null,{"children":{"v":"$$5 off"}}]\n')
    assert flight.deref("$a:props:children:v") == "$5 off"
    assert flight.deref("$$5 off") == "$5 off"
    assert flight.deref("$undefined") is None
    assert flight.deref("$a:props:missing") is None
    assert flight.deref("plain") == "plain"


def test_json_ld_flattens_graphs_and_skips_broken_blocks():
    html = (
        '<script type="application/ld+json">{"@graph":[{"@type":"Product"}]}</script>'
        '<script type="application/ld+json">{broken</script>'
        '<script type="application/ld+json">[{"@type":["Thing","BreadcrumbList"]}]</script>'
    )
    objects = json_ld(html)
    assert len(objects) == 2
    assert ld_of_type(objects, "BreadcrumbList") == [
        {"@type": ["Thing", "BreadcrumbList"]}
    ]


def test_find_key_is_depth_first_in_document_order():
    tree = {"a": {"k": 1}, "b": [{"k": 2}, {"c": {"k": 3}}]}
    assert list(find_key(tree, "k")) == [1, 2, 3]
