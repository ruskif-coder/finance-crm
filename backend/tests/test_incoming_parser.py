# -*- coding: utf-8 -*-
"""Парсер входящего XML/PDF: поля, месяц услуги и честный manual-статус."""
from app.incoming.parser import parse_document

XML = """<?xml version="1.0" encoding="windows-1251"?>
<Файл><Документ><СодСч ДатаДок="30.09.2026" НомерДок="D-1">
  <СведТовЦенПок КолТов="1" НаимЕдИзм="усл." НаимТов="Услуга за сентябрь 2026"
     НомСтр="1" СтТовБезНДС="1000.00" СтТовУчНал="1220.00" ЦенаТов="1220.00">
    <НалСт>22%</НалСт><СумНал><СумНал>220.00</СумНал></СумНал>
  </СведТовЦенПок>
  <ВсегоОпл СтТовБезНДСВсего="1000.00" СтТовУчНалВсего="1220.00"/>
  <СвПрод><ИдСв><СвЮЛУч НаимОрг="ООО Поставщик" ИННЮЛ="7701234567" КПП="770101001"/></ИдСв></СвПрод>
</СодСч></Документ></Файл>""".encode("cp1251")


def test_xml_invoice_fields_and_month():
    d = parse_document("invoice.xml", XML)
    assert d["kind"] == "счёт"
    assert d["number"] == "D-1"
    assert d["seller_inn"] == "7701234567"
    assert d["service_month"] == "2026-09"
    assert d["total"] == 1220.00
    assert d["items"][0]["description"] == "Услуга за сентябрь 2026"


def test_broken_pdf_is_manual_not_invented():
    d = parse_document("scan.pdf", b"not a pdf")
    assert d["parse_status"] == "manual"
    assert d["kind"] in ("прочее", "счёт")
