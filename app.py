import streamlit as st
import pandas as pd
import io
import datetime
from fpdf import FPDF

# ---------- TAX CALCULATION LOGIC ----------

def slab_tax(income, age=30):
    # Old regime deduction slabs
    if age < 60:
        exemption_limit = 250000
        slabs = [(250000, 0), (500000, 0.05), (1000000, 0.2)]
    elif age < 80:
        exemption_limit = 300000
        slabs = [(300000, 0), (500000, 0.05), (1000000, 0.2)]
    else:
        exemption_limit = 500000
        slabs = [(500000, 0), (1000000, 0.2)]
    tax = 0
    prev_limit = exemption_limit
    for limit, rate in slabs:
        if income > limit:
            tax += (limit - prev_limit) * rate
            prev_limit = limit
        else:
            tax += max(0, income - prev_limit) * rate
            break
    if income > 1000000:
        tax += (income - 1000000) * 0.3
    return tax

def calculate_taxable_salary(salary, standard_deduction_limit, section_10_exemptions):
    standard_deduction = min(standard_deduction_limit, salary)
    taxable_salary = max(0, salary - standard_deduction - section_10_exemptions)
    return taxable_salary, standard_deduction

def calculate_tax_old_regime(taxable_income, age):
    tax = slab_tax(taxable_income, age=age)
    return tax + tax * 0.04  # plus cess

def calculate_tax_new_regime(taxable_income):
    slabs = [
        (300000, 0),
        (600000, 0.05),
        (900000, 0.1),
        (1200000, 0.15),
        (1500000, 0.2),
        (1800000, 0.25),
    ]
    tax = 0
    prev = 0
    for limit, rate in slabs:
        if taxable_income > limit:
            tax += (limit - prev) * rate
            prev = limit
        else:
            tax += (taxable_income - prev) * rate
            return tax + tax * 0.04
    if taxable_income > 1800000:
        tax += (taxable_income - 1800000) * 0.3
    return tax + tax * 0.04

def calculate_capital_gains_tax(
    cg_ltcg_112a_before_23july, cg_ltcg_112a_after_23july,
    cg_ltcg_112_before_23july, cg_ltcg_112_after_23july,
    cg_stcg_111a_before_23july, cg_stcg_111a_after_23july,
    cg_other_stcg
):
    # Exemption
    LTCG_112A_EXEMPTION = 125000

    # Apply exemption using LIFO: start with 'after 23 July'
    exempt_after = min(cg_ltcg_112a_after_23july, LTCG_112A_EXEMPTION)
    remaining_exemption = LTCG_112A_EXEMPTION - exempt_after
    exempt_before = min(cg_ltcg_112a_before_23july, remaining_exemption)

    taxable_112a_after = cg_ltcg_112a_after_23july - exempt_after
    taxable_112a_before = cg_ltcg_112a_before_23july - exempt_before

    tax_ltcg_112a_before = taxable_112a_before * 0.10
    tax_ltcg_112a_after = taxable_112a_after * 0.125

    # LTCG u/s 112
    tax_ltcg_112_before = cg_ltcg_112_before_23july * 0.20
    tax_ltcg_112_after = cg_ltcg_112_after_23july * 0.125

    # STCG u/s 111A
    tax_stcg_111a_before = cg_stcg_111a_before_23july * 0.15
    tax_stcg_111a_after = cg_stcg_111a_after_23july * 0.20

    # Other STCG at slab rate
    tax_other_stcg = slab_tax(cg_other_stcg)

    total_tax = (
        tax_ltcg_112a_before + tax_ltcg_112a_after +
        tax_ltcg_112_before + tax_ltcg_112_after +
        tax_stcg_111a_before + tax_stcg_111a_after +
        tax_other_stcg
    )
    tax_with_cess = total_tax + total_tax * 0.04
    return (
        tax_with_cess,
        tax_ltcg_112a_before,
        tax_ltcg_112a_after,
        tax_ltcg_112_before,
        tax_ltcg_112_after,
        tax_stcg_111a_before,
        tax_stcg_111a_after,
        tax_other_stcg
    )



def calculate_section_10_exemptions(
    hra_received, basic_salary, rent_paid, metro,
    lta_received, professional_tax, other_section_10_allowances
):
    if rent_paid == 0:
        hra_exemption = 0
    else:
        hra_1 = hra_received
        hra_2 = 0.5 * basic_salary if metro else 0.4 * basic_salary
        hra_3 = rent_paid - 0.1 * basic_salary
        hra_exemption = max(0, min(hra_1, hra_2, hra_3))
    return hra_exemption + lta_received + professional_tax + other_section_10_allowances

def compute_total_tax(inc_salary_taxable, inc_other, cg_tax, tds, tcs, adv_tax):
    gross_tax = inc_salary_taxable + inc_other + cg_tax
    tax_paid = tds + tcs + adv_tax
    return gross_tax, tax_paid, max(0, gross_tax - tax_paid)

# ---------- PDF GENERATION CLASS ----------

class PDF(FPDF):
    def header(self):
        self.set_font('DejaVu', 'B', 16)
        self.cell(0, 10, 'Income Tax Computation Summary for AY 2025-26', border=False, ln=1, align='C')
        self.ln(4)

    def footer(self):
        self.set_y(-15)
        self.set_font('DejaVu', '', 8)
        self.cell(0, 10, f'Page {self.page_no()}', align='C')

# ---------- PDF GENERATION FUNCTION ----------

def generate_pdf(df_summary, assessee_info):
    class StylishPDF(FPDF):
        def header(self):
            self.set_fill_color(30, 144, 255)  # Dodger blue
            self.set_text_color(255)
            self.set_font('DejaVu', 'B', 15)
            self.cell(0, 12, 'Income Tax Computation Summary for AY 2025-26', ln=1, align='C', fill=True)
            self.ln(4)

        def footer(self):
            self.set_y(-15)
            self.set_font('DejaVu', 'I', 8)
            self.set_text_color(128)
            self.cell(0, 10, f'Page {self.page_no()}', align='C')

    pdf = StylishPDF()
    pdf.add_font('DejaVu', '', 'DejaVuSans.ttf', uni=True)
    pdf.add_font('DejaVu', 'B', 'DejaVuSans-Bold.ttf', uni=True)
    pdf.add_font('DejaVu', 'I', 'DejaVuSans-Oblique.ttf', uni=True)
    pdf.add_page()

    # Assessee Information Section
    pdf.set_font('DejaVu', 'B', 12)
    pdf.set_text_color(0)
    pdf.cell(0, 10, "Assessee Information", ln=1)
    pdf.set_draw_color(192, 192, 192)
    pdf.set_line_width(0.3)
    pdf.set_font('DejaVu', '', 11)
    for key, value in assessee_info.items():
        pdf.cell(50, 8, f"{key}:", border=0)
        pdf.cell(0, 8, f"{value}", border=0, ln=1)

    pdf.ln(5)

    # Income and Tax Summary Table
    pdf.set_font('DejaVu', 'B', 12)
    pdf.set_text_color(0)
    pdf.cell(0, 10, "Income and Tax Summary", ln=1)

    pdf.set_font('DejaVu', 'B', 10)
    pdf.set_fill_color(220, 230, 241)
    pdf.cell(100, 8, "Head", border=1, fill=True)
    pdf.cell(40, 8, "Amount (₹)", border=1, align='R', fill=True)
    pdf.ln()

    pdf.set_font('DejaVu', '', 10)
    row_fill = False
    for _, row in df_summary.iterrows():
        if "Total" in row['Head'] or "Net Tax" in row['Head']:
            pdf.set_font('DejaVu', 'B', 10)
        else:
            pdf.set_font('DejaVu', '', 10)

        pdf.set_fill_color(245, 245, 245) if row_fill else pdf.set_fill_color(255, 255, 255)
        pdf.cell(100, 8, str(row['Head']), border=1, fill=row_fill)
        pdf.cell(40, 8, f"{row['Amount (₹)']:,}", border=1, align='R', fill=row_fill)
        pdf.ln()
        row_fill = not row_fill

    pdf.ln(5)
    pdf.set_font('DejaVu', 'I', 9)
    pdf.set_text_color(100)
    pdf.cell(0, 10, "Note: All amounts in Indian Rupees (₹)", ln=1)

    buffer = io.BytesIO()
    pdf.output(buffer)
    buffer.seek(0)
    return buffer.read()




# ---------- EXCEL GENERATION FUNCTION ----------

def generate_excel(df_summary, assessee_info):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df_summary.to_excel(writer, sheet_name='Summary', index=False)
        df_assessee = pd.DataFrame(list(assessee_info.items()), columns=['Field', 'Value'])
        df_assessee.to_excel(writer, sheet_name='Assessee Info', index=False)

        workbook = writer.book
        # Styles
        currency_format = workbook.add_format({'num_format': '₹#,##0', 'align': 'right'})
        header_format = workbook.add_format({
            'bold': True, 'bg_color': '#1E90FF', 'font_color': 'white', 'border': 1, 'align': 'center'
        })
        zebra_format_1 = workbook.add_format({'bg_color': '#F5F5F5'})
        zebra_format_2 = workbook.add_format({'bg_color': '#FFFFFF'})
        bold_format = workbook.add_format({'bold': True, 'border': 1})
        
        # Summary sheet formatting
        summary_ws = writer.sheets['Summary']
        summary_ws.set_column('A:A', 50)
        summary_ws.set_column('B:B', 20, currency_format)

        # Apply header format
        for col_num, value in enumerate(df_summary.columns.values):
            summary_ws.write(0, col_num, value, header_format)

        # Zebra stripe
        for row_num in range(1, len(df_summary) + 1):
            fill = zebra_format_1 if row_num % 2 == 0 else zebra_format_2
            summary_ws.set_row(row_num, None, fill)
            if "Total" in df_summary.iloc[row_num - 1]['Head'] or "Net Tax" in df_summary.iloc[row_num - 1]['Head']:
                summary_ws.set_row(row_num, None, bold_format)

        # Assessee Info formatting
        info_ws = writer.sheets['Assessee Info']
        info_ws.set_column('A:A', 25)
        info_ws.set_column('B:B', 45)
        info_ws.write_row('A1', df_assessee.columns, header_format)

    output.seek(0)
    return output.read()


def main():
    st.title("Income Tax Calculator for AY 2025‑26 (India)")

    # Assessee Information
    name = st.text_input("Full Name")
    pan = st.text_input("PAN Number")
    # Date of Birth input with format validation
    dob_input = st.text_input("Date of Birth (DD/MM/YYYY)")

    dob = None  # <- this prevents the UnboundLocalError
    age = None
    dob_error = None
    if dob_input:
        try:
            dob = datetime.datetime.strptime(dob_input, "%d/%m/%Y").date()
            today = datetime.date.today()
            age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            if age < 0 or age > 120:
                dob_error = "Entered DOB results in invalid age."
        except ValueError:
            dob_error = "Invalid Date format. Please enter as DD/MM/YYYY."

    if dob_error:
        st.error(dob_error)
    else:
        if age is not None:
            st.success(f"Calculated Age: {age} years")
        else:
            age = st.number_input("Age", min_value=1, max_value=120)  # fallback if no DOB entered

    resident_status = st.selectbox("Residential Status", [ "Resident", "Non-Resident", "Resident but Not Ordinarily Resident"])

    assessee_info = {"Name": name, "PAN": pan, "DOB": dob, "Age": age, "Residential Status": resident_status}

    st.header("Income Details")
    salary_before_deduction = st.number_input("Gross Salary (before standard deduction) ₹", min_value=0, step=1000)

    st.markdown("### Section 10 Exemptions for Salary (Old Regime Only)")
    basic_salary = st.number_input("Basic Salary ₹", min_value=0, step=1000)
    hra_received = st.number_input("House Rent Allowance (HRA) received ₹", min_value=0, step=1000)
    rent_paid = st.number_input("Rent Paid ₹", min_value=0, step=1000)
    metro = st.checkbox("Metro city for HRA calculation?")
    lta_received = st.number_input("Leave Travel Allowance (LTA) received ₹", min_value=0, step=1000)
    professional_tax = st.number_input("Professional Tax paid ₹", min_value=0, step=100)
    other_section_10_allowances = st.number_input("Other Section 10 Allowances ₹", min_value=0, step=1000)

    st.subheader("Other Income")
    other_income = st.number_input("Other Income (Interest, Rent, etc.) ₹", min_value=0, step=1000)

    st.subheader("Capital Gains")
    st.markdown("**LTCG u/s 112A (Equity, Mutual Funds etc.)**")
    cg_ltcg_112a_before_23july = st.number_input("LTCG u/s 112A before 23 July 2024 ₹", min_value=0, step=1000)
    cg_ltcg_112a_after_23july = st.number_input("LTCG u/s 112A on or after 23 July 2024 ₹", min_value=0, step=1000)

    st.markdown("**LTCG u/s 112 (Other assets like property, gold etc.)**")
    cg_ltcg_112_before_23july = st.number_input("LTCG u/s 112 before 23 July 2024 ₹", min_value=0, step=1000)
    cg_ltcg_112_after_23july = st.number_input("LTCG u/s 112 on or after 23 July 2024 ₹", min_value=0, step=1000)

    st.markdown("**STCG u/s 111A (Listed Shares, Mutual Funds)**")
    cg_stcg_111a_before_23july = st.number_input("STCG u/s 111A before 23 July 2024 ₹", min_value=0, step=1000)
    cg_stcg_111a_after_23july = st.number_input("STCG u/s 111A on or after 23 July 2024 ₹", min_value=0, step=1000)

    st.markdown("**Other STCG (Taxed as per slab)**")
    cg_other_stcg = st.number_input("Other STCG (e.g., unlisted shares, etc.) ₹", min_value=0, step=1000)

    st.subheader("Tax Paid")
    tds = st.number_input("TDS deducted ₹", min_value=0, step=1000)
    tcs = st.number_input("TCS collected ₹", min_value=0, step=1000)
    advance_tax = st.number_input("Advance Tax paid ₹", min_value=0, step=1000)

    regime = st.radio("Choose Tax Regime", ("Old Regime", "New Regime"))

    if st.button("Calculate Tax"):
        section_10_exemptions = 0
        if regime == "Old Regime":
            section_10_exemptions = calculate_section_10_exemptions(
                hra_received, basic_salary, rent_paid, metro,
                lta_received, professional_tax, other_section_10_allowances
            )

        standard_deduction_limit = 75000 if regime == "New Regime" else 50000
        taxable_salary, standard_deduction = calculate_taxable_salary(
            salary_before_deduction, standard_deduction_limit, section_10_exemptions
        )
        total_income_for_slab = taxable_salary + other_income

        if regime == "Old Regime":
            income_tax = calculate_tax_old_regime(total_income_for_slab, age)
        else:
            income_tax = calculate_tax_new_regime(total_income_for_slab)

        cg_tax, tax_ltcg_112a_before, tax_ltcg_112a_after, tax_ltcg_112_before, tax_ltcg_112_after, tax_stcg_111a_before, tax_stcg_111a_after, tax_other_stcg = calculate_capital_gains_tax(
            cg_ltcg_112a_before_23july, cg_ltcg_112a_after_23july,
            cg_ltcg_112_before_23july, cg_ltcg_112_after_23july,
            cg_stcg_111a_before_23july, cg_stcg_111a_after_23july,
            cg_other_stcg)


        total_tax_liability = income_tax + cg_tax
        gross_tax, tax_paid, net_tax_payable = compute_total_tax(
            income_tax, other_income, cg_tax, tds, tcs, advance_tax
        )

        capital_gains_income = (
            cg_ltcg_112a_before_23july + cg_ltcg_112a_after_23july +
            cg_ltcg_112_before_23july + cg_ltcg_112_after_23july +
            cg_stcg_111a_before_23july + cg_stcg_111a_after_23july +
            cg_other_stcg)

        st.subheader("Tax Computation Summary")

        summary_data = [
            {"Head": "Gross Salary", "Amount (₹)": salary_before_deduction},
            {"Head": f"Standard Deduction ({standard_deduction_limit:,})", "Amount (₹)": standard_deduction},
            {"Head": "Section 10 Exemptions (Old Regime only)", "Amount (₹)": section_10_exemptions},
            {"Head": "Taxable Salary", "Amount (₹)": taxable_salary},

            # Insert capital gains income here (before other income)
            {"Head": "Capital Gains Income", "Amount (₹)": capital_gains_income},

            {"Head": "Other Income", "Amount (₹)": other_income},
            {"Head": "Total Income (Salary + Capital Gains + Other)", "Amount (₹)": total_income_for_slab + capital_gains_income},

            {"Head": "Income Tax @ Slab Rates (incl. cess)", "Amount (₹)": income_tax},

            # Keep Capital Gains Tax and its details exactly as before
            {"Head": "Capital Gains Tax (incl. cess)", "Amount (₹)": cg_tax},
            {"Head": "  LTCG u/s 112A before 23 Jul 2024 @10%", "Amount (₹)": tax_ltcg_112a_before},
            {"Head": "  LTCG u/s 112A on/after 23 Jul 2024 @12.5%", "Amount (₹)": tax_ltcg_112a_after},
            {"Head": "  LTCG u/s 112 before 23 Jul 2024 @20%", "Amount (₹)": tax_ltcg_112_before},
            {"Head": "  LTCG u/s 112 on/after 23 Jul 2024 @12.5%", "Amount (₹)": tax_ltcg_112_after},
            {"Head": "  STCG u/s 111A before 23 Jul 2024 @15%", "Amount (₹)": tax_stcg_111a_before},
            {"Head": "  STCG u/s 111A on/after 23 Jul 2024 @20%", "Amount (₹)": tax_stcg_111a_after},
            {"Head": "  Other STCG @Slab Rate", "Amount (₹)": tax_other_stcg},

            {"Head": "Total Tax Liability", "Amount (₹)": total_tax_liability},
            {"Head": "TDS + TCS + Advance Tax Paid", "Amount (₹)": tds + tcs + advance_tax},
            {"Head": "Net Tax Payable", "Amount (₹)": net_tax_payable},
            ]

        df_summary = pd.DataFrame(summary_data)
        st.table(pd.DataFrame(summary_data).style.format({"Amount (₹)": "₹ {:,.2f}"}))

        # PDF & Excel generation follows...
        # generate_pdf and generate_excel untouched as in original
        # Provide download buttons

        # PDF
        pdf_bytes = generate_pdf(df_summary, assessee_info)
        st.download_button(
            label="Download Summary as PDF",
            data=pdf_bytes,
            file_name="Income_Tax_Summary_AY_2025_26.pdf",
            mime="application/pdf"
        )

        # Excel
        excel_bytes = generate_excel(df_summary, assessee_info)
        st.download_button(
            label="Download Summary as Excel",
            data=excel_bytes,
            file_name="Income_Tax_Summary_AY_2025_26.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )

if __name__ == "__main__":
    main()
