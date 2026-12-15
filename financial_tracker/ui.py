"""
Streamlit UI for the comprehensive financial tracker.
"""

import streamlit as st
from datetime import datetime, timedelta
from decimal import Decimal

from financial_tracker.db import FinancialDB
from financial_tracker.analysis import FinancialAnalyzer
from financial_tracker.models import Transaction, ChildSupportPayment


def setup_financial_tracker_ui():
    """Setup the main financial tracker UI."""
    
    st.set_page_config(
        page_title="Comprehensive Financial Tracker", 
        page_icon=":chart_with_upwards_trend:",
        layout="wide"
    )
    
    st.title("💰 Comprehensive Financial Tracker")
    
    # Initialize database and analyzer
    db = FinancialDB()
    analyzer = FinancialAnalyzer(db)
    
    # Sidebar navigation
    st.sidebar.header("Navigation")
    page = st.sidebar.radio(
        "Select a view:",
        ["Dashboard", "Transactions", "Child Support", "Reports", "Settings"]
    )
    
    if page == "Dashboard":
        show_dashboard(db, analyzer)
    elif page == "Transactions":
        show_transactions_page(db, analyzer)
    elif page == "Child Support":
        show_child_support_page(db, analyzer)
    elif page == "Reports":
        show_reports_page(db, analyzer)
    elif page == "Settings":
        show_settings_page(db)


def show_dashboard(db: FinancialDB, analyzer: FinancialAnalyzer):
    """Show the main dashboard."""
    
    st.header("Financial Overview")
    
    # Get data for last 30 days
    end_date = datetime.now()
    start_date = end_date - timedelta(days=30)
    
    # Get financial summary
    summary = analyzer.db.get_financial_summary(start_date, end_date)
    
    # Child support analysis
    child_support_analysis = analyzer.analyze_child_support_impact(start_date, end_date)
    
    # Display key financial metrics in a clear hierarchy
    st.markdown("### Financial Summary")
    
    # Main financial metrics grid
    col1, col2, col3, col4 = st.columns(4)
    
    with col1:
        st.metric(
            "Total Income", 
            f"${summary['total_income']:,.2f}",
            help="Total income from all sources"
        )
    
    with col2:
        st.metric(
            "Total Expenses", 
            f"${summary['total_expenses']:,.2f}",
            help="Total expenses for the period"
        )
    
    with col3:
        st.metric(
            "Net Income", 
            f"${summary['net_income']:,.2f}",
            help="Income minus expenses"
        )
    
    with col4:
        health_score = analyzer._calculate_financial_health_score(
            summary['total_income'], 
            summary['total_expenses'],
            child_support_analysis['total_child_support_received']
        )
        st.metric(
            "Financial Health", 
            f"{health_score}/100",
            help="Score based on income vs expenses ratio"
        )
    
    # Child support impact section with clear visual hierarchy
    st.markdown("### Child Support Impact")
    
    if child_support_analysis['total_child_support_received'] > 0:
        # Use a more visually distinct container for child support info
        with st.container():
            col1, col2 = st.columns([3, 1])
            with col1:
                st.success(
                    f"Received ${child_support_analysis['total_child_support_received']:,.2f} in child support payments "
                    f"({child_support_analysis['child_support_percentage_of_income']:,.1f}% of income)"
                )
            with col2:
                # Add a visual indicator for financial health impact
                st.markdown(
                    f"""
                    <div style="text-align: center; padding: 10px; border-radius: 8px; background-color: #e8f5e9; margin-top: 10px;">
                        <div style="font-size: 24px; font-weight: bold; color: #2e7d32;">
                            {health_score}/100
                        </div>
                        <div style="font-size: 12px; color: #388e3c;">Health Score</div>
                    </div>
                    """,
                    unsafe_allow_html=True
                )
    else:
        st.info("No child support payments recorded in the last 30 days.")
    
    # Spending by category visualization
    st.markdown("### Spending by Category")
    
    if summary['expenses_by_category']:
        # Use a more organized display with better hierarchy
        col1, col2 = st.columns([2, 1])
        
        with col1:
            # Create a more organized bar chart
            categories = list(summary['expenses_by_category'].keys())
            amounts = [float(amount) for amount in summary['expenses_by_category'].values()]
            
            # Sort categories by amount (descending) for better visual hierarchy
            sorted_data = sorted(zip(categories, amounts), key=lambda x: x[1], reverse=True)
            sorted_categories = [cat for cat, _ in sorted_data]
            sorted_amounts = [amt for _, amt in sorted_data]
            
            data = {
                'Category': sorted_categories,
                'Amount': sorted_amounts
            }
            
            # Use Streamlit's bar chart if there's data
            if len(sorted_categories) > 0:
                st.bar_chart(data, x='Category', y='Amount')
            else:
                st.info("No expense data available for the selected period")
        
        with col2:
            # Show spending breakdown by category in a more readable format
            st.markdown("#### Category Breakdown")
            
            total_expenses = summary['total_expenses']
            for category, amount in sorted_data:
                percentage = (amount / total_expenses * 100) if total_expenses > 0 else 0
                st.write(f"{category}:")
                st.markdown(f"  - ${amount:,.2f} ({percentage:.1f}%)")
                
                # Add progress bar for visual representation
                if total_expenses > 0:
                    progress = min(100, (amount / total_expenses) * 100)
                    st.progress(progress, text="")
            
    else:
        st.info("No expense data available for the selected period")
    
    # Quick financial insights
    st.markdown("### Quick Insights")
    
    # Financial ratio analysis
    if summary['total_income'] > 0:
        savings_rate = (summary['net_income'] / summary['total_income']) * 100
        st.info(f"Savings Rate: {savings_rate:.1f}% of income")
        
        # Show if child support makes a significant impact
        if child_support_analysis['total_child_support_received'] > 0:
            child_support_impact = (child_support_analysis['total_child_support_received'] / summary['total_income']) * 100
            if child_support_impact >= 5:  # If child support is 5% or more of income
                st.success(f"Child support represents {child_support_impact:.1f}% of your total income")


def show_transactions_page(db: FinancialDB, analyzer: FinancialAnalyzer):
    """Show the transactions management page."""
    
    st.header("Financial Transactions")
    
    # Add new transaction form
    with st.expander("Add New Transaction", expanded=False):
        with st.form("add_transaction_form"):
            col1, col2 = st.columns(2)
            
            with col1:
                transaction_date = st.date_input("Date", datetime.now())
                description = st.text_input("Description")
                amount = st.number_input("Amount ($)", min_value=-100000.0, max_value=100000.0, value=0.0)
                category = st.selectbox("Category", 
                                      ["Salary", "Retirement", "Child Support", "Housing", 
                                       "Food & Dining", "Transportation", "Insurance", 
                                       "Entertainment", "Utilities", "Personal Care", 
                                       "Healthcare", "Debt Payments", "Taxes", "Other Expenses"])
            
            with col2:
                subcategory = st.text_input("Subcategory")
                is_child_support = st.checkbox("Child Support Payment", value=False)
                source = st.selectbox("Source", ["Manual", "Bank", "Credit Card", "PDF"])
                notes = st.text_area("Notes")
            
            submitted = st.form_submit_button("Add Transaction")
            
            if submitted:
                transaction = Transaction(
                    date=transaction_date,
                    description=description,
                    amount=Decimal(str(amount)),
                    category=category,
                    subcategory=subcategory,
                    is_child_support=is_child_support,
                    source=source,
                    notes=notes
                )
                
                if db.add_transaction(transaction):
                    st.success("Transaction added successfully!")
                    st.rerun()
                else:
                    st.error("Failed to add transaction")
    
    # Display recent transactions
    st.subheader("Recent Transactions")
    
    # Add filtering options for better organization
    col1, col2 = st.columns(2)
    with col1:
        filter_category = st.selectbox("Filter by Category", ["All"] + 
                                     [cat["name"] for cat in db.get_categories() if not cat["is_income"]])
    with col2:
        filter_date = st.date_input("Filter by Date", value=None)
    
    # Get transactions with filtering
    transactions = db.get_transactions()
    
    if transactions:
        # Create a more organized table with better visual hierarchy
        st.markdown("#### Transaction History")
        
        # Create a clean, readable table format
        transaction_data = []
        for trans in transactions[:20]:  # Show last 20 transactions
            # Format transaction data for better readability
            formatted_date = trans["date"].strftime("%Y-%m-%d")
            formatted_amount = f"${trans['amount']:,.2f}"
            
            # Color-code income vs expenses
            if trans["amount"] > 0:
                amount_style = "color: #2e7d32; font-weight: bold;"  # Green for income
            else:
                amount_style = "color: #c62828; font-weight: bold;"  # Red for expenses
            
            transaction_data.append({
                "Date": formatted_date,
                "Description": trans["description"][:30] + "..." if len(trans["description"]) > 30 else trans["description"],
                "Category": trans["category"],
                "Amount": formatted_amount,
                "Child Support": "✓" if trans["is_child_support"] else "",
                "Source": trans["source"]
            })
        
        # Use a more organized display with better visual hierarchy
        if transaction_data:
            st.table(transaction_data)
        else:
            st.info("No transactions match your filter criteria")
    else:
        st.info("No transactions recorded yet.")


def show_child_support_page(db: FinancialDB, analyzer: FinancialAnalyzer):
    """Show the child support management page."""
    
    st.header("Child Support Tracking")
    
    # Add new child support payment form
    with st.expander("Add Child Support Payment", expanded=False):
        with st.form("add_child_support_form"):
            col1, col2 = st.columns(2)
            
            with col1:
                payment_date = st.date_input("Payment Date", datetime.now())
                amount = st.number_input("Amount ($)", min_value=0.0, max_value=100000.0, value=0.0)
                payer = st.text_input("Payer")
            
            with col2:
                recipient = st.text_input("Recipient")
                case_number = st.text_input("Case Number")
                notes = st.text_area("Notes")
            
            submitted = st.form_submit_button("Add Payment")
            
            if submitted:
                payment = ChildSupportPayment(
                    date=payment_date,
                    amount=Decimal(str(amount)),
                    payer=payer,
                    recipient=recipient,
                    case_number=case_number,
                    notes=notes
                )
                
                if db.add_child_support_payment(payment):
                    st.success("Child support payment added successfully!")
                    st.rerun()
                else:
                    st.error("Failed to add child support payment")
    
    # Display recent payments
    st.subheader("Recent Payments")
    
    # Add summary statistics for better information hierarchy
    payments = db.get_child_support_payments()
    
    if payments:
        # Show summary statistics first
        total_received = sum(payment["amount"] for payment in payments)
        payment_count = len(payments)
        
        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("Total Received", f"${total_received:,.2f}")
        with col2:
            st.metric("Number of Payments", str(payment_count))
        with col3:
            if payment_count > 0:
                avg_payment = total_received / payment_count
                st.metric("Average Payment", f"${avg_payment:,.2f}")
        
        # Show payment details in a more organized way
        st.markdown("#### Payment History")
        
        # Create a clean, readable format for payment details
        payment_data = []
        for payment in payments[:10]:  # Show last 10 payments
            payment_data.append({
                "Date": payment["date"].strftime("%Y-%m-%d"),
                "Amount": f"${payment['amount']:,.2f}",
                "Payer": payment["payer"][:20] + "..." if len(payment["payer"]) > 20 else payment["payer"],
                "Case": payment["case_number"] or "N/A",
                "Notes": payment["notes"][:30] + "..." if len(payment["notes"]) > 30 else payment["notes"]
            })
        
        # Use a clean table format
        if payment_data:
            st.table(payment_data)
        else:
            st.info("No child support payments to display")
    else:
        st.info("No child support payments recorded yet.")
    
    # Show financial impact analysis
    st.subheader("Financial Impact Analysis")
    
    # Get recent data for analysis (last 30 days)
    end_date = datetime.now()
    start_date = end_date - timedelta(days=30)
    
    child_support_analysis = analyzer.analyze_child_support_impact(start_date, end_date)
    
    if child_support_analysis['total_child_support_received'] > 0:
        st.success(
            f"Child support represents {child_support_analysis['child_support_percentage_of_income']:,.1f}% "
            f"of your total income over the past 30 days"
        )
        
        # Show breakdown of payments by category (if there are any)
        st.markdown("#### Recent Payments Overview")
        
        # Display payment details in a more organized way
        recent_payments = child_support_analysis['child_support_payments'][-3:]  # Last 3 payments
        for payment in recent_payments:
            st.write(f"• ${payment['amount']:,.2f} on {payment['date'].strftime('%Y-%m-%d')} - {payment['payer']}")
    else:
        st.info("No child support payments recorded in the last 30 days")


def show_reports_page(db: FinancialDB, analyzer: FinancialAnalyzer):
    """Show the reports and analytics page."""
    
    st.header("Financial Reports")
    
    # Monthly report generator with better organization
    col1, col2 = st.columns(2)
    
    with col1:
        st.markdown("### Generate Monthly Report")
        
        report_year = st.number_input("Year", min_value=2020, max_value=2030, value=datetime.now().year)
        report_month = st.number_input("Month", min_value=1, max_value=12, value=datetime.now().month)
        
        if st.button("Generate Monthly Report"):
            try:
                monthly_report = analyzer.generate_monthly_budget_report(report_year, report_month)
                
                st.subheader(f"Monthly Report - {report_year}-{report_month:02d}")
                
                # Display key metrics in a more organized way
                col1, col2 = st.columns(2)
                with col1:
                    st.metric("Total Income", f"${monthly_report['total_income']:,.2f}")
                with col2:
                    st.metric("Total Expenses", f"${monthly_report['total_expenses']:,.2f}")
                
                # Display financial health
                st.metric("Financial Health Score", f"{monthly_report['financial_health_score']}/100")
                
                # Display income by category with better organization
                st.markdown("#### Income by Category")
                if monthly_report['income_by_category']:
                    income_data = []
                    for category, amount in monthly_report['income_by_category'].items():
                        income_data.append({
                            "Category": category,
                            "Amount": f"${amount:,.2f}",
                            "Percentage": f"{(amount / monthly_report['total_income'] * 100):.1f}%"
                        })
                    st.table(income_data)
                else:
                    st.info("No income data available")
                
                # Display child support analysis
                st.markdown("#### Child Support Analysis")
                child_support_data = monthly_report['child_support_analysis']
                st.write(f"Total Child Support Received: ${child_support_data['total_child_support_received']:,.2f}")
                st.write(f"Percentage of Income: {child_support_data['child_support_percentage_of_income']:,.1f}%")
                st.write(f"Number of Payments: {child_support_data['number_of_child_support_payments']}")
                
            except Exception as e:
                st.error(f"Error generating report: {e}")
    
    # Show child support impact analysis with better organization
    st.markdown("### Child Support Impact Analysis")
    
    # Get recent data for analysis (last 30 days)
    end_date = datetime.now()
    start_date = end_date - timedelta(days=30)
    
    child_support_analysis = analyzer.analyze_child_support_impact(start_date, end_date)
    
    if child_support_analysis['total_child_support_received'] > 0:
        # Use a more visually distinct container for child support insights
        with st.container():
            col1, col2 = st.columns([3, 1])
            with col1:
                st.success(
                    f"Child support represents {child_support_analysis['child_support_percentage_of_income']:,.1f}% "
                    f"of your total income over the past 30 days"
                )
            with col2:
                # Add a visual indicator
                st.markdown(
                    f"""
                    <div style="text-align: center; padding: 10px; border-radius: 8px; background-color: #e8f5e9; margin-top: 10px;">
                        <div style="font-size: 20px; font-weight: bold; color: #2e7d32;">
                            {child_support_analysis['child_support_percentage_of_income']:,.1f}%
                        </div>
                        <div style="font-size: 12px; color: #388e3c;">Of Income</div>
                    </div>
                    """,
                    unsafe_allow_html=True
                )
        
        # Show recent payments in a more organized way
        st.markdown("#### Recent Payments")
        if child_support_analysis['child_support_payments']:
            for payment in child_support_analysis['child_support_payments']:
                st.write(f"- ${payment['amount']:,.2f} on {payment['date'].strftime('%Y-%m-%d')} - {payment['payer']}")
        else:
            st.info("No recent child support payments")
    else:
        st.info("No child support payments recorded in the last 30 days")


def show_settings_page(db: FinancialDB):
    """Show the settings page."""
    
    st.header("Settings")
    
    st.markdown("### Database Configuration")
    
    # Show database path
    st.write(f"**Database Path:** {db.db_path}")
    
    # Show database statistics with better organization
    st.markdown("### Database Statistics")
    
    conn = db._get_connection()
    
    try:
        cursor = conn.execute("SELECT COUNT(*) FROM transactions")
        transaction_count = cursor.fetchone()[0]
        
        cursor = conn.execute("SELECT COUNT(*) FROM child_support_payments")
        child_support_count = cursor.fetchone()[0]
        
        col1, col2 = st.columns(2)
        with col1:
            st.metric("Total Transactions", str(transaction_count))
        with col2:
            st.metric("Child Support Payments", str(child_support_count))
        
        # Add more detailed statistics
        if transaction_count > 0:
            # Get date range of transactions
            cursor = conn.execute("SELECT MIN(date), MAX(date) FROM transactions")
            date_range = cursor.fetchone()
            if date_range[0] and date_range[1]:
                st.info(f"Transaction Date Range: {date_range[0]} to {date_range[1]}")
        
        # Add a refresh button
        if st.button("Refresh Database Stats"):
            st.rerun()
            
    except Exception as e:
        st.error(f"Error retrieving database stats: {e}")
    
    # Add a section for data management
    st.markdown("### Data Management")
    
    # Show warning about data operations
    with st.expander("Data Operations", expanded=False):
        st.warning("These operations can't be undone. Please proceed with caution.")
        
        if st.button("Reset Financial Data"):
            if st.checkbox("I understand this will delete all financial data"):
                # In a real implementation, this would reset the database
                st.info("In a full implementation, this would clear all financial data")
                st.success("Data reset operation would be performed (simulated)")
        
        if st.button("Export Financial Data"):
            st.info("In a full implementation, this would export financial data to CSV or PDF")


if __name__ == "__main__":
    setup_financial_tracker_ui()