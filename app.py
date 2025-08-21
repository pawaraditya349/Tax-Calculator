
import streamlit as st
import pandas as pd
import io
import datetime
import base64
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
    return tax  # return BEFORE cess

def calculate_taxable_salary(salary, standard_deduction_limit, section_10_exemptions):
    standard_deduction = min(standard_deduction_limit, salary)
    taxable_salary = max(0, salary - standard_deduction - section_10_exemptions)
    return taxable_salary, standard_deduction

def calculate_tax_old_regime(taxable_income, age):
    # Return base tax before cess (no changes to slabs)
    return slab_tax(taxable_income, age=age)

def calculate_tax_new_regime(taxable_income):
    # FY 2024-25 (AY 2025-26) New Regime slabs (NO cess here):
    # Up to 3,00,000: 0%
    # 3,00,001–7,00,000: 5%
    # 7,00,001–10,00,000: 10%
    # 10,00,001–12,00,000: 15%
    # 12,00,001–15,00,000: 20%
    # Above 15,00,000: 30%
    slabs = [
        (300000, 0.00),
        (700000, 0.05),
        (1000000, 0.10),
        (1200000, 0.15),
        (1500000, 0.20),
    ]
    tax = 0
    prev = 0
    for limit, rate in slabs:
        if taxable_income > limit:
            tax += (limit - prev) * rate
            prev = limit
        else:
            tax += (taxable_income - prev) * rate
            return tax  # BEFORE cess
    # Above ₹15,00,000 @ 30%
    tax += (taxable_income - 1500000) * 0.30
    return tax  # BEFORE cess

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

    total_tax_before_cess = (
        tax_ltcg_112a_before + tax_ltcg_112a_after +
        tax_ltcg_112_before + tax_ltcg_112_after +
        tax_stcg_111a_before + tax_stcg_111a_after +
        tax_other_stcg
    )
    # Return BEFORE cess; cess will be added after rebate
    return (
        total_tax_before_cess,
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
    # NOTE: Keeping this for backward-compatibility; NOT used in new flow.
    gross_tax = inc_salary_taxable + inc_other + cg_tax
    tax_paid = tds + tcs + adv_tax
    return gross_tax, tax_paid, gross_tax - tax_paid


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
            self.set_fill_color(30, 144, 255)  # Dodger Blue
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

    # ---- Assessee Info ----
    pdf.set_font('DejaVu', 'B', 12)
    pdf.set_text_color(0)
    pdf.cell(0, 10, "Assessee Information", ln=1)
    pdf.set_font('DejaVu', '', 11)
    for key, value in assessee_info.items():
        pdf.cell(50, 8, f"{key}:", border=0)
        pdf.cell(0, 8, f"{value}", border=0, ln=1)

    pdf.ln(5)

    # ---- Table Header ----
    pdf.set_font('DejaVu', 'B', 11)
    pdf.set_fill_color(220, 230, 241)
    pdf.cell(80, 8, "Head", border=1, fill=True)
    pdf.cell(40, 8, "Old Regime", border=1, align='R', fill=True)
    pdf.cell(40, 8, "New Regime", border=1, align='R', fill=True)
    pdf.ln()

    # ---- Table Rows ----
    pdf.set_font('DejaVu', '', 10)
    row_fill = False
    for _, row in df_summary.iterrows():
        head_text = str(row['Head'])

        # Bold font for totals and final result
        if "Total" in head_text or "Final Result" in head_text or "Net Tax" in head_text or "Refund" in head_text:
            pdf.set_font('DejaVu', 'B', 10)
        else:
            pdf.set_font('DejaVu', '', 10)

        # Row fill (zebra striping)
        pdf.set_fill_color(245, 245, 245) if row_fill else pdf.set_fill_color(255, 255, 255)

        if head_text == "Final Result":
            # Prepare display strings
            old_val = row["Old Regime"]
            old_str = old_val if isinstance(old_val, str) else f"₹ {old_val:,.2f}"

            new_val = row["New Regime"]
            new_str = new_val if isinstance(new_val, str) else f"₹ {new_val:,.2f}"

            # Column setup
            col_widths = [80, 40, 40]
            aligns = ["L", "R", "R"]
            texts = [head_text, old_str, new_str]
            line_h = 8

            x0 = pdf.get_x()
            y0 = pdf.get_y()

            # --- calculate how many lines each cell needs (respecting explicit \n) ---
            def count_lines(txt, width):
                txt = str(txt)
                parts = txt.split("\n")
                total = 0
                for part in parts:
                    # empty line still counts
                    if part == "":
                        total += 1
                        continue
                    words = part.split(" ")
                    cur = ""
                    for w in words:
                        test = (cur + " " + w).strip()
                        # a little margin left/right so it doesn’t touch borders
                        if pdf.get_string_width(test) <= (width - 2):
                            cur = test
                        else:
                            total += 1
                            cur = w
                    if cur != "" or part == "":
                        total += 1
                return max(1, total)

            max_lines = max(count_lines(texts[i], col_widths[i]) for i in range(3))
            row_h = max_lines * line_h

            # --- draw one row with equal height across all 3 columns ---
            # (use zebra fill color already set above)
            x = x0
            for w in col_widths:
                pdf.rect(x, y0, w, row_h, style="DF")  # Draw + Fill (keeps borders aligned)
                x += w

            # --- write the text inside each rectangle (no borders here) ---
            x = x0
            for i, w in enumerate(col_widths):
                pdf.set_xy(x + 1, y0 + 1)  # small padding
                pdf.multi_cell(w - 2, line_h, str(texts[i]), align=aligns[i])
                x += w

            # move cursor to start of next row
            pdf.set_xy(x0, y0 + row_h)

        else:
            # Normal rows (unchanged)
            pdf.cell(80, 8, head_text, border=1, fill=row_fill)

            old_val = row["Old Regime"]
            old_str = f"₹ {old_val:,.2f}" if isinstance(old_val, (int, float)) else str(old_val)
            pdf.cell(40, 8, old_str, border=1, align='R', fill=row_fill)

            new_val = row["New Regime"]
            new_str = f"₹ {new_val:,.2f}" if isinstance(new_val, (int, float)) else str(new_val)
            pdf.cell(40, 8, new_str, border=1, align='R', fill=row_fill)

            pdf.ln(8)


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
        # Write main summary with 3 columns
        df_summary.to_excel(writer, sheet_name='Summary', index=False)

        # Assessee Info in second sheet
        df_assessee = pd.DataFrame(list(assessee_info.items()), columns=['Field', 'Value'])
        df_assessee.to_excel(writer, sheet_name='Assessee Info', index=False)

        workbook = writer.book

        # Styles
        currency_format = workbook.add_format({'num_format': '₹#,##0.00', 'align': 'right'})
        header_format = workbook.add_format({
            'bold': True, 'bg_color': '#1E90FF', 'font_color': 'white', 'border': 1, 'align': 'center'
        })
        zebra_format_1 = workbook.add_format({'bg_color': '#F5F5F5'})
        zebra_format_2 = workbook.add_format({'bg_color': '#FFFFFF'})
        bold_format = workbook.add_format({'bold': True, 'border': 1})

        # ---- Summary Sheet ----
        summary_ws = writer.sheets['Summary']
        summary_ws.set_column('A:A', 50)   # Head column
        summary_ws.set_column('B:C', 20, currency_format)  # Both regime columns formatted as currency

        # Apply header format
        for col_num, value in enumerate(df_summary.columns.values):
            summary_ws.write(0, col_num, value, header_format)

        # Zebra stripes + bolding for totals/refunds
        for row_num in range(1, len(df_summary) + 1):
            fill = zebra_format_1 if row_num % 2 == 0 else zebra_format_2
            summary_ws.set_row(row_num, None, fill)

            head_text = str(df_summary.iloc[row_num - 1]['Head'])
            if any(x in head_text for x in ["Total", "Net Tax", "Refund"]):
                summary_ws.set_row(row_num, None, bold_format)

        # ---- Assessee Info Sheet ----
        info_ws = writer.sheets['Assessee Info']
        info_ws.set_column('A:A', 25)
        info_ws.set_column('B:B', 45)
        info_ws.write_row('A1', df_assessee.columns, header_format)

    output.seek(0)
    return output.read()

def get_base64_download_link(file_bytes, filename, label, mime_type):
    b64 = base64.b64encode(file_bytes).decode()
    href = f'<a href="data:{mime_type};base64,{b64}" download="{filename}">{label}</a>'
    return href

def main():
    st.title("Income Tax Calculator for AY 2025-26 (India)")

    # -------- Form: collect all inputs together --------
    with st.form("tax_form", clear_on_submit=False):
        # Assessee info
        name = st.text_input("Full Name")
        pan = st.text_input("PAN Number")
        dob_input = st.text_input("Date of Birth (DD/MM/YYYY)  • leave empty if you’ll enter Age below")
        age_input = st.number_input("Age (used if DOB left empty)", min_value=1, max_value=120, value=30)
        resident_status = st.selectbox(
            "Residential Status",
            ["Resident", "Non-Resident", "Resident but Not Ordinarily Resident"]
        )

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
        cg_ltcg_112a_before_23july = st.number_input("LTCG u/s 112A before 23 July 2024 ₹", min_value=0, step=1000)
        cg_ltcg_112a_after_23july = st.number_input("LTCG u/s 112A on or after 23 July 2024 ₹", min_value=0, step=1000)
        cg_ltcg_112_before_23july = st.number_input("LTCG u/s 112 before 23 July 2024 ₹", min_value=0, step=1000)
        cg_ltcg_112_after_23july = st.number_input("LTCG u/s 112 on or after 23 July 2024 ₹", min_value=0, step=1000)
        cg_stcg_111a_before_23july = st.number_input("STCG u/s 111A before 23 July 2024 ₹", min_value=0, step=1000)
        cg_stcg_111a_after_23july = st.number_input("STCG u/s 111A on or after 23 July 2024 ₹", min_value=0, step=1000)
        cg_other_stcg = st.number_input("Other STCG (e.g., unlisted shares, etc.) ₹", min_value=0, step=1000)

        st.subheader("Tax Paid")
        tds = st.number_input("TDS deducted ₹", min_value=0, step=1000)
        tcs = st.number_input("TCS collected ₹", min_value=0, step=1000)
        advance_tax = st.number_input("Advance Tax paid ₹", min_value=0, step=1000)

        submitted = st.form_submit_button("Calculate Tax")

    # -------- After submit: compute and render once --------
    if submitted:
        # Decide age / DOB
        dob = None
        age = None
        dob_error = None
        if dob_input.strip():
            try:
                dob = datetime.datetime.strptime(dob_input.strip(), "%d/%m/%Y").date()
                today = datetime.date.today()
                age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
                if age < 0 or age > 120:
                    dob_error = "Entered DOB results in invalid age."
            except ValueError:
                dob_error = "Invalid Date format. Please enter as DD/MM/YYYY."
        else:
            age = int(age_input)

        if dob_error:
            st.error(dob_error)
            st.stop()

        assessee_info = {"Name": name, "PAN": pan, "DOB": dob, "Age": age, "Residential Status": resident_status}

        # ---------- Old Regime ----------
        section_10_exemptions_old = calculate_section_10_exemptions(
            hra_received, basic_salary, rent_paid, metro,
            lta_received, professional_tax, other_section_10_allowances
        )
        std_deduction_old = 50000
        taxable_salary_old, _ = calculate_taxable_salary(salary_before_deduction, std_deduction_old, section_10_exemptions_old)
        total_income_old = taxable_salary_old + other_income
        base_tax_old = calculate_tax_old_regime(total_income_old, age)  # BEFORE cess
        cg_tax_old, *_ = calculate_capital_gains_tax(
            cg_ltcg_112a_before_23july, cg_ltcg_112a_after_23july,
            cg_ltcg_112_before_23july, cg_ltcg_112_after_23july,
            cg_stcg_111a_before_23july, cg_stcg_111a_after_23july,
            cg_other_stcg
        )
        precess_tax_old = base_tax_old + cg_tax_old
        rebate_old = min(precess_tax_old, 12500) if total_income_old <= 500000 else 0.0
        tax_after_rebate_old = max(0.0, precess_tax_old - rebate_old)
        cess_old = tax_after_rebate_old * 0.04
        total_tax_liability_old = tax_after_rebate_old + cess_old
        tax_paid_old = tds + tcs + advance_tax
        balance_old = total_tax_liability_old - tax_paid_old
        final_old = "Net Tax Payable" if balance_old > 0 else "Refund Receivable" if balance_old < 0 else "No Tax / Refund"
        final_amt_old = abs(balance_old)

        # ---------- New Regime ----------
        section_10_exemptions_new = 0
        std_deduction_new = 75000
        taxable_salary_new, _ = calculate_taxable_salary(salary_before_deduction, std_deduction_new, section_10_exemptions_new)
        total_income_new = taxable_salary_new + other_income
        base_tax_new = calculate_tax_new_regime(total_income_new)  # BEFORE cess
        cg_tax_new, *_ = calculate_capital_gains_tax(
            cg_ltcg_112a_before_23july, cg_ltcg_112a_after_23july,
            cg_ltcg_112_before_23july, cg_ltcg_112_after_23july,
            cg_stcg_111a_before_23july, cg_stcg_111a_after_23july,
            cg_other_stcg
        )
        precess_tax_new = base_tax_new + cg_tax_new
        rebate_new = min(precess_tax_new, 25000) if total_income_new <= 700000 else 0.0
        tax_after_rebate_new = max(0.0, precess_tax_new - rebate_new)
        cess_new = tax_after_rebate_new * 0.04
        total_tax_liability_new = tax_after_rebate_new + cess_new
        tax_paid_new = tds + tcs + advance_tax
        balance_new = total_tax_liability_new - tax_paid_new
        final_new = "Net Tax Payable" if balance_new > 0 else "Refund Receivable" if balance_new < 0 else "No Tax / Refund"
        final_amt_new = abs(balance_new)

        # ---------- Build Comparison ----------
        comparison_data = [
            {"Head": "Gross Salary", "Old Regime": salary_before_deduction, "New Regime": salary_before_deduction},
            {"Head": "Standard Deduction", "Old Regime": std_deduction_old, "New Regime": std_deduction_new},
            {"Head": "Section 10 Exemptions", "Old Regime": section_10_exemptions_old, "New Regime": section_10_exemptions_new},
            {"Head": "Taxable Salary", "Old Regime": taxable_salary_old, "New Regime": taxable_salary_new},
            {"Head": "Other Income", "Old Regime": other_income, "New Regime": other_income},
            {"Head": "Total Income", "Old Regime": total_income_old, "New Regime": total_income_new},
            {"Head": "Income Tax @ Slab Rates", "Old Regime": base_tax_old, "New Regime": base_tax_new},
            {"Head": "Capital Gains Tax", "Old Regime": cg_tax_old, "New Regime": cg_tax_new},
            {"Head": "Rebate u/s 87A", "Old Regime": -rebate_old, "New Regime": -rebate_new},
            {"Head": "Health & Education Cess (4%)", "Old Regime": cess_old, "New Regime": cess_new},
            {"Head": "Total Tax Liability", "Old Regime": total_tax_liability_old, "New Regime": total_tax_liability_new},
            {"Head": "TDS + TCS + Advance Tax Paid", "Old Regime": tds + tcs + advance_tax, "New Regime": tds + tcs + advance_tax},
            {"Head": "Final Result", "Old Regime": f"{final_old}: ₹{final_amt_old:,.2f}", "New Regime": f"{final_new}: ₹{final_amt_new:,.2f}"},
        ]
        df_compare = pd.DataFrame(comparison_data)
        df_compare[["Old Regime", "New Regime"]] = df_compare[["Old Regime", "New Regime"]].applymap(
            lambda x: f"₹ {x:,.2f}" if isinstance(x, (int, float)) else x
        )

        # Cache to session state and render
        st.session_state["df_compare_screen"] = df_compare
        st.session_state["assessee_info"] = {"Name": name, "PAN": pan, "DOB": dob, "Age": age, "Residential Status": resident_status}
        st.session_state["pdf_bytes"] = generate_pdf(df_compare, st.session_state["assessee_info"])
        st.session_state["excel_bytes"] = generate_excel(df_compare, st.session_state["assessee_info"])

    # -------- Show results only when available --------
    if "df_compare_screen" in st.session_state:
        st.subheader("Comparison of Old vs New Regime")
        st.dataframe(st.session_state["df_compare_screen"], use_container_width=True)

        st.markdown(
            get_base64_download_link(
                st.session_state["pdf_bytes"],
                "Income_Tax_Comparison_AY_2025_26.pdf",
                "📄 Download PDF",
                "application/pdf"
            ),
            unsafe_allow_html=True
        )

        st.markdown(
            get_base64_download_link(
                st.session_state["excel_bytes"],
                "Income_Tax_Comparison_AY_2025_26.xlsx",
                "📊 Download Excel",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
            unsafe_allow_html=True
        )


if __name__ == "__main__":
    main()
