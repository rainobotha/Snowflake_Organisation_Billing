import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from datetime import datetime, timedelta, date
from snowflake.snowpark.context import get_active_session

# Initialize Snowflake session
session = get_active_session()

# Page configuration
st.set_page_config(
    page_title="Organization Billing Analyzer",
    page_icon="🏢",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom styling
st.markdown("""
<style>
    .main-header {
        background: linear-gradient(135deg, #1f4e79, #4a90e2);
        padding: 2rem;
        margin: -1rem -1rem 2rem -1rem;
        border-radius: 0 0 15px 15px;
        text-align: center;
        color: white;
    }
    .metric-card {
        background: white;
        border: 1px solid #e0e0e0;
        border-radius: 10px;
        padding: 1.5rem;
        margin: 0.5rem 0;
        box-shadow: 0 2px 8px rgba(0,0,0,0.1);
    }
    .cost-high { color: #d7153a; font-weight: bold; }
    .cost-medium { color: #ff9500; font-weight: bold; }
    .cost-low { color: #00a908; font-weight: bold; }
</style>
""", unsafe_allow_html=True)

# Header
st.markdown("""
<div class="main-header">
    <h1>🏢 Organization Billing Analyzer</h1>
    <p>Simple & Direct Analysis of Snowflake Organization Usage</p>
</div>
""", unsafe_allow_html=True)

# Helper functions


@st.cache_data
def get_organization_accounts():
    """Get all accounts in the organization"""
    try:
        query = """
        SELECT ACCOUNT_NAME, ACCOUNT_LOCATOR, ORGANIZATION_NAME, REGION_GROUP
        FROM SNOWFLAKE.ORGANIZATION_USAGE.ACCOUNTS
        WHERE DELETED_ON IS NULL
        ORDER BY ACCOUNT_NAME
        """
        df = session.sql(query).to_pandas()
        st.success(f"✅ Found {len(df)} accounts in organization")
        return df
    except Exception as e:
        st.error(f"❌ Error loading accounts: {str(e)}")
        # Try a simpler query
        try:
            simple_query = "SELECT COUNT(*) as account_count FROM SNOWFLAKE.ORGANIZATION_USAGE.ACCOUNTS"
            result = session.sql(simple_query).to_pandas()
            st.info(f"ℹ️ Can access ACCOUNTS table, found {result['ACCOUNT_COUNT'].iloc[0]} total accounts")
        except Exception as e2:
            st.error(f"❌ Cannot access ORGANIZATION_USAGE.ACCOUNTS: {str(e2)}")
        return pd.DataFrame()

@st.cache_data 
def get_usage_data_from_warehouse_credits(start_date, end_date, selected_accounts=None):
    """Create basic usage data from warehouse credits as final fallback"""
    try:
        # Convert dates to proper string format
        start_str = start_date.strftime('%Y-%m-%d')
        end_str = end_date.strftime('%Y-%m-%d')
        
        account_filter = ""
        if selected_accounts and len(selected_accounts) > 0:
            accounts_str = "', '".join(selected_accounts)  
            account_filter = f"AND ACCOUNT_NAME IN ('{accounts_str}')"
        
        # Convert warehouse credits to usage data
        query = f"""
        SELECT 
            DATE_TRUNC('day', START_TIME) AS USAGE_DATE,
            ACCOUNT_NAME,
            'COMPUTE' AS SERVICE_TYPE,
            SUM(CREDITS_USED) AS USAGE_IN_CURRENCY,
            'USD' AS CURRENCY
        FROM SNOWFLAKE.ORGANIZATION_USAGE.WAREHOUSE_METERING_HISTORY
        WHERE DATE_TRUNC('day', START_TIME) >= '{start_str}'
            AND DATE_TRUNC('day', START_TIME) <= '{end_str}'
            {account_filter}
        GROUP BY DATE_TRUNC('day', START_TIME), ACCOUNT_NAME
        ORDER BY USAGE_DATE DESC, ACCOUNT_NAME
        """
        
        df = session.sql(query).to_pandas()
        
        if len(df) > 0:
            df['USAGE_DATE'] = pd.to_datetime(df['USAGE_DATE'])
            df['USAGE_IN_CURRENCY'] = pd.to_numeric(df['USAGE_IN_CURRENCY'], errors='coerce').fillna(0)
            return df
        else:
            return pd.DataFrame()
            
    except Exception as e:
        st.error(f"❌ Error creating data from warehouse credits: {str(e)}")
        return pd.DataFrame()

@st.cache_data
def get_usage_data_alternative(start_date, end_date, selected_accounts=None):
    """Get usage data from METERING_DAILY_HISTORY using credits as cost estimate"""
    try:
        # Convert dates to proper string format
        start_str = start_date.strftime('%Y-%m-%d')
        end_str = end_date.strftime('%Y-%m-%d')
        
        account_filter = ""
        if selected_accounts and len(selected_accounts) > 0:
            accounts_str = "', '".join(selected_accounts)
            account_filter = f"AND ACCOUNT_NAME IN ('{accounts_str}')"
        
        # Use credits as a cost proxy (multiply by approximate cost per credit)
        query = f"""
        SELECT 
            USAGE_DATE,
            ACCOUNT_NAME,
            SERVICE_TYPE,
            CREDITS_USED * 2.5 AS USAGE_IN_CURRENCY,
            'USD' AS CURRENCY
        FROM SNOWFLAKE.ORGANIZATION_USAGE.METERING_DAILY_HISTORY
        WHERE USAGE_DATE >= '{start_str}'
            AND USAGE_DATE <= '{end_str}'
            {account_filter}
        ORDER BY USAGE_DATE DESC, ACCOUNT_NAME, SERVICE_TYPE
        """
        
        df = session.sql(query).to_pandas()
        
        if len(df) > 0:
            df['USAGE_DATE'] = pd.to_datetime(df['USAGE_DATE'])
            df['USAGE_IN_CURRENCY'] = pd.to_numeric(df['USAGE_IN_CURRENCY'], errors='coerce').fillna(0)
            return df
        else:
            # Try final fallback - create data from warehouse credits
            return get_usage_data_from_warehouse_credits(start_date, end_date, selected_accounts)
            
    except Exception as e:
        st.error(f"❌ Error with alternative table: {str(e)}")
        # Try final fallback
        return get_usage_data_from_warehouse_credits(start_date, end_date, selected_accounts)

@st.cache_data
def get_usage_data(start_date, end_date, selected_accounts=None):
    """Get usage data for selected period and accounts - tries multiple tables"""
    try:
        # Convert dates to proper string format
        start_str = start_date.strftime('%Y-%m-%d')
        end_str = end_date.strftime('%Y-%m-%d')
        
        account_filter = ""
        if selected_accounts and len(selected_accounts) > 0:
            accounts_str = "', '".join(selected_accounts)
            account_filter = f"AND ACCOUNT_NAME IN ('{accounts_str}')"
        
        # Try USAGE_IN_CURRENCY_DAILY first, but with better error handling
        try:
            query = f"""
            SELECT 
                USAGE_DATE,
                ACCOUNT_NAME,
                SERVICE_TYPE,
                USAGE_IN_CURRENCY,
                CURRENCY
            FROM SNOWFLAKE.ORGANIZATION_USAGE.USAGE_IN_CURRENCY_DAILY
            WHERE USAGE_DATE >= '{start_str}'
                AND USAGE_DATE <= '{end_str}'
                {account_filter}
            ORDER BY USAGE_DATE DESC, ACCOUNT_NAME, SERVICE_TYPE
            """
            
            df = session.sql(query).to_pandas()
            
            if len(df) == 0:
                st.info("📊 USAGE_IN_CURRENCY_DAILY table exists but returned no data for this period")
                return get_usage_data_alternative(start_date, end_date, selected_accounts)
            
            df['USAGE_DATE'] = pd.to_datetime(df['USAGE_DATE'])
            df['USAGE_IN_CURRENCY'] = pd.to_numeric(df['USAGE_IN_CURRENCY'], errors='coerce').fillna(0)
            st.success(f"✅ Loaded {len(df)} records from USAGE_IN_CURRENCY_DAILY")
            return df
            
        except Exception as e:
            st.warning(f"⚠️ USAGE_IN_CURRENCY_DAILY not accessible: {str(e)}")
            st.info("🔄 Trying alternative data source...")
            return get_usage_data_alternative(start_date, end_date, selected_accounts)
        
    except Exception as e:
        st.error(f"❌ Error loading from USAGE_IN_CURRENCY_DAILY: {str(e)}")
        st.info("🔄 Trying alternative data source...")
        # Try alternative table
        return get_usage_data_alternative(start_date, end_date, selected_accounts)

@st.cache_data
def get_storage_data(start_date, end_date, selected_accounts=None):
    """Get storage usage data with dynamic column detection"""
    try:
        # Convert dates to proper string format
        start_str = start_date.strftime('%Y-%m-%d')
        end_str = end_date.strftime('%Y-%m-%d')
        
        account_filter = ""
        if selected_accounts and len(selected_accounts) > 0:
            accounts_str = "', '".join(selected_accounts)
            account_filter = f"AND ACCOUNT_NAME IN ('{accounts_str}')"
        
        # Try STORAGE_DAILY_HISTORY first
        try:
            query = f"""
            SELECT 
                USAGE_DATE,
                ACCOUNT_NAME,
                SERVICE_TYPE,
                AVERAGE_BYTES,
                CREDITS,
                ORGANIZATION_NAME,
                REGION,
                ACCOUNT_LOCATOR
            FROM SNOWFLAKE.ORGANIZATION_USAGE.STORAGE_DAILY_HISTORY
            WHERE USAGE_DATE >= '{start_str}'
                AND USAGE_DATE <= '{end_str}'
                {account_filter}
            ORDER BY USAGE_DATE DESC, ACCOUNT_NAME, SERVICE_TYPE
            """
            
            df = session.sql(query).to_pandas()
            
            if len(df) > 0:
                df['USAGE_DATE'] = pd.to_datetime(df['USAGE_DATE'])
                # Convert bytes to TB for better readability
                df['AVERAGE_BYTES'] = pd.to_numeric(df['AVERAGE_BYTES'], errors='coerce').fillna(0)
                df['CREDITS'] = pd.to_numeric(df['CREDITS'], errors='coerce').fillna(0)
                # Create TB columns
                df['AVERAGE_STORAGE_TB'] = df['AVERAGE_BYTES'] / (1024**4)  # Convert bytes to TB
                
                st.success(f"✅ Loaded {len(df)} storage records from STORAGE_DAILY_HISTORY")
                return df
            else:
                st.info("📊 STORAGE_DAILY_HISTORY table accessible but no data for this period")
                return pd.DataFrame()
                
        except Exception as e:
            st.warning(f"⚠️ STORAGE_DAILY_HISTORY not accessible: {str(e)}")
            # Try alternative table
            try:
                query = f"""
                SELECT 
                    USAGE_DATE,
                    ACCOUNT_NAME,
                    'STORAGE' AS SERVICE_TYPE,
                    CREDITS_USED * 23 AS STORAGE_BYTES_ESTIMATE,
                    CREDITS_USED * 23 / (1024*1024*1024*1024) AS STORAGE_TB_ESTIMATE
                FROM SNOWFLAKE.ORGANIZATION_USAGE.METERING_DAILY_HISTORY
                WHERE USAGE_DATE >= '{start_str}'
                    AND USAGE_DATE <= '{end_str}'
                    AND SERVICE_TYPE = 'STORAGE'
                    {account_filter}
                ORDER BY USAGE_DATE DESC, ACCOUNT_NAME
                """
                
                df = session.sql(query).to_pandas()
                if len(df) > 0:
                    df['USAGE_DATE'] = pd.to_datetime(df['USAGE_DATE'])
                    df['STORAGE_BYTES_ESTIMATE'] = pd.to_numeric(df['STORAGE_BYTES_ESTIMATE'], errors='coerce').fillna(0)
                    df['STORAGE_TB_ESTIMATE'] = pd.to_numeric(df['STORAGE_TB_ESTIMATE'], errors='coerce').fillna(0)
                    st.info("📊 Using storage estimates from METERING_DAILY_HISTORY")
                    return df
                else:
                    return pd.DataFrame()
            except Exception as e2:
                st.error(f"❌ Error accessing storage data: {str(e2)}")
                return pd.DataFrame()
                
    except Exception as e:
        st.error(f"❌ Error loading storage data: {str(e)}")
        return pd.DataFrame()

@st.cache_data
def get_compute_data(start_date, end_date, selected_accounts=None):
    """Get warehouse/compute usage data with dynamic column detection"""
    try:
        # Convert dates to proper string format
        start_str = start_date.strftime('%Y-%m-%d')
        end_str = end_date.strftime('%Y-%m-%d')
        
        account_filter = ""
        if selected_accounts and len(selected_accounts) > 0:
            accounts_str = "', '".join(selected_accounts)
            account_filter = f"AND ACCOUNT_NAME IN ('{accounts_str}')"
        
        # Check what columns are available in WAREHOUSE_METERING_HISTORY
        try:
            column_check_query = """
            SELECT * FROM SNOWFLAKE.ORGANIZATION_USAGE.WAREHOUSE_METERING_HISTORY
            LIMIT 1
            """
            sample_df = session.sql(column_check_query).to_pandas()
            available_columns = list(sample_df.columns)
            
            # Build credit columns based on what's available
            credit_columns = []
            if 'CREDITS_USED' in available_columns:
                credit_columns.append('SUM(CREDITS_USED) AS CREDITS_USED')
            if 'CREDITS_USED_COMPUTE' in available_columns:
                credit_columns.append('SUM(CREDITS_USED_COMPUTE) AS CREDITS_USED_COMPUTE')
            elif 'CREDITS_USED_COMPUTE_CHARGES' in available_columns:
                credit_columns.append('SUM(CREDITS_USED_COMPUTE_CHARGES) AS CREDITS_USED_COMPUTE')
            else:
                credit_columns.append('0 AS CREDITS_USED_COMPUTE')
                
            if 'CREDITS_USED_CLOUD_SERVICES' in available_columns:
                credit_columns.append('SUM(CREDITS_USED_CLOUD_SERVICES) AS CREDITS_USED_CLOUD_SERVICES')
            elif 'CREDITS_USED_CLOUD_SERVICE_CHARGES' in available_columns:
                credit_columns.append('SUM(CREDITS_USED_CLOUD_SERVICE_CHARGES) AS CREDITS_USED_CLOUD_SERVICES')
            else:
                credit_columns.append('0 AS CREDITS_USED_CLOUD_SERVICES')
                
        except:
            # Fallback to basic credits only
            credit_columns = [
                'SUM(CREDITS_USED) AS CREDITS_USED',
                '0 AS CREDITS_USED_COMPUTE',
                '0 AS CREDITS_USED_CLOUD_SERVICES'
            ]
        
        query = f"""
        SELECT 
            DATE_TRUNC('day', START_TIME) AS USAGE_DATE,
            ACCOUNT_NAME,
            WAREHOUSE_NAME,
            {', '.join(credit_columns)}
        FROM SNOWFLAKE.ORGANIZATION_USAGE.WAREHOUSE_METERING_HISTORY
        WHERE DATE_TRUNC('day', START_TIME) >= '{start_str}'
            AND DATE_TRUNC('day', START_TIME) <= '{end_str}'
            {account_filter}
        GROUP BY DATE_TRUNC('day', START_TIME), ACCOUNT_NAME, WAREHOUSE_NAME
        ORDER BY USAGE_DATE DESC, ACCOUNT_NAME, WAREHOUSE_NAME
        """
        
        df = session.sql(query).to_pandas()
        
        if len(df) > 0:
            df['USAGE_DATE'] = pd.to_datetime(df['USAGE_DATE'])
            numeric_cols = ['CREDITS_USED', 'CREDITS_USED_COMPUTE', 'CREDITS_USED_CLOUD_SERVICES']
            for col in numeric_cols:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)
            
        return df
    except Exception as e:
        st.error(f"❌ Error loading compute data: {str(e)}")
        try:
            st.code(f"Query attempted:\n{query}")
        except:
            st.code("Query construction failed")
        return pd.DataFrame()

def generate_monthly_bill_simple(account_name, year, month):
    """Generate a simple monthly bill for an account including storage costs"""
    try:
        # Calculate date range for the month
        first_day = date(year, month, 1)
        if month == 12:
            last_day = date(year + 1, 1, 1) - timedelta(days=1)
        else:
            last_day = date(year, month + 1, 1) - timedelta(days=1)
        
        # Convert to strings for SQL
        first_day_str = first_day.strftime('%Y-%m-%d')
        last_day_str = last_day.strftime('%Y-%m-%d')
        
        # Generate bill for the specified period
        
        # Try to get usage data from multiple sources
        usage_df = pd.DataFrame()
        
        # First try USAGE_IN_CURRENCY_DAILY
        try:
            usage_query = f"""
            SELECT 
                SERVICE_TYPE,
                SUM(USAGE_IN_CURRENCY) AS TOTAL_COST,
                CURRENCY,
                COUNT(*) AS USAGE_DAYS
            FROM SNOWFLAKE.ORGANIZATION_USAGE.USAGE_IN_CURRENCY_DAILY
            WHERE ACCOUNT_NAME = '{account_name}'
                AND USAGE_DATE >= '{first_day_str}'
                AND USAGE_DATE <= '{last_day_str}'
            GROUP BY SERVICE_TYPE, CURRENCY
            ORDER BY TOTAL_COST DESC
            """
            
            usage_df = session.sql(usage_query).to_pandas()
            usage_df['TOTAL_COST'] = pd.to_numeric(usage_df['TOTAL_COST'], errors='coerce').fillna(0)
            
            if len(usage_df) == 0:
                raise ValueError("No data in primary table")
                
        except:
            # Try METERING_DAILY_HISTORY
            try:
                usage_query = f"""
                SELECT 
                    SERVICE_TYPE,
                    SUM(USAGE_IN_CURRENCY) AS TOTAL_COST,
                    CURRENCY,
                    COUNT(*) AS USAGE_DAYS
                FROM SNOWFLAKE.ORGANIZATION_USAGE.METERING_DAILY_HISTORY
                WHERE ACCOUNT_NAME = '{account_name}'
                    AND USAGE_DATE >= '{first_day_str}'
                    AND USAGE_DATE <= '{last_day_str}'
                GROUP BY SERVICE_TYPE, CURRENCY
                ORDER BY TOTAL_COST DESC
                """
                
                usage_df = session.sql(usage_query).to_pandas()
                usage_df['TOTAL_COST'] = pd.to_numeric(usage_df['TOTAL_COST'], errors='coerce').fillna(0)
                
                if len(usage_df) == 0:
                    raise ValueError("No data in alternative table")
                    
            except:
                # Final fallback - create from warehouse credits
                usage_query = f"""
                SELECT 
                    'COMPUTE' AS SERVICE_TYPE,
                    SUM(CREDITS_USED) AS TOTAL_COST,
                    'USD' AS CURRENCY,
                    COUNT(DISTINCT DATE_TRUNC('day', START_TIME)) AS USAGE_DAYS
                FROM SNOWFLAKE.ORGANIZATION_USAGE.WAREHOUSE_METERING_HISTORY
                WHERE ACCOUNT_NAME = '{account_name}'
                    AND DATE_TRUNC('day', START_TIME) >= '{first_day_str}'
                    AND DATE_TRUNC('day', START_TIME) <= '{last_day_str}'
                GROUP BY 'COMPUTE', 'USD'
                """
                
                usage_df = session.sql(usage_query).to_pandas()
                usage_df['TOTAL_COST'] = pd.to_numeric(usage_df['TOTAL_COST'], errors='coerce').fillna(0)
        
        # Get storage data for the month
        storage_df = pd.DataFrame()
        try:
            storage_query = f"""
            SELECT 
                SERVICE_TYPE,
                AVG(AVERAGE_BYTES) / (1024*1024*1024*1024) AS AVG_STORAGE_TB,
                SUM(CREDITS) AS TOTAL_STORAGE_CREDITS,
                REGION
            FROM SNOWFLAKE.ORGANIZATION_USAGE.STORAGE_DAILY_HISTORY
            WHERE ACCOUNT_NAME = '{account_name}'
                AND USAGE_DATE >= '{first_day_str}'
                AND USAGE_DATE <= '{last_day_str}'
            GROUP BY SERVICE_TYPE, REGION
            ORDER BY AVG_STORAGE_TB DESC
            """
            
            storage_df = session.sql(storage_query).to_pandas()
            
            # Ensure numeric columns
            numeric_cols = ['AVG_STORAGE_TB', 'TOTAL_STORAGE_CREDITS']
            for col in numeric_cols:
                if col in storage_df.columns:
                    storage_df[col] = pd.to_numeric(storage_df[col], errors='coerce').fillna(0)
                    
        except Exception as e:
            # Try alternative approach using metering data
            try:
                storage_query = f"""
                SELECT 
                    'STORAGE' AS SERVICE_TYPE,
                    SUM(CREDITS_USED * 23) / (1024*1024*1024*1024) AS STORAGE_TB_ESTIMATE
                FROM SNOWFLAKE.ORGANIZATION_USAGE.METERING_DAILY_HISTORY
                WHERE ACCOUNT_NAME = '{account_name}'
                    AND USAGE_DATE >= '{first_day_str}'
                    AND USAGE_DATE <= '{last_day_str}'
                    AND SERVICE_TYPE = 'STORAGE'
                GROUP BY 'STORAGE'
                """
                
                storage_df = session.sql(storage_query).to_pandas()
                if len(storage_df) > 0:
                    storage_df['STORAGE_TB_ESTIMATE'] = pd.to_numeric(storage_df['STORAGE_TB_ESTIMATE'], errors='coerce').fillna(0)
            except:
                storage_df = pd.DataFrame()

        # Get compute details for the month - with error handling for column availability
        compute_df = pd.DataFrame()
        try:
            # Check what columns are available
            column_check_query = """
            SELECT * FROM SNOWFLAKE.ORGANIZATION_USAGE.WAREHOUSE_METERING_HISTORY
            LIMIT 1
            """
            sample_df = session.sql(column_check_query).to_pandas()
            available_columns = list(sample_df.columns)
            
            # Build query based on available columns
            credit_columns = []
            if 'CREDITS_USED' in available_columns:
                credit_columns.append('SUM(CREDITS_USED) AS TOTAL_CREDITS')
            if 'CREDITS_USED_COMPUTE' in available_columns:
                credit_columns.append('SUM(CREDITS_USED_COMPUTE) AS COMPUTE_CREDITS')
            elif 'CREDITS_USED_COMPUTE_CHARGES' in available_columns:
                credit_columns.append('SUM(CREDITS_USED_COMPUTE_CHARGES) AS COMPUTE_CREDITS')
            else:
                credit_columns.append('0 AS COMPUTE_CREDITS')
                
            if 'CREDITS_USED_CLOUD_SERVICES' in available_columns:
                credit_columns.append('SUM(CREDITS_USED_CLOUD_SERVICES) AS CLOUD_SERVICES_CREDITS')
            elif 'CREDITS_USED_CLOUD_SERVICE_CHARGES' in available_columns:
                credit_columns.append('SUM(CREDITS_USED_CLOUD_SERVICE_CHARGES) AS CLOUD_SERVICES_CREDITS')
            else:
                credit_columns.append('0 AS CLOUD_SERVICES_CREDITS')
            
            compute_query = f"""
            SELECT 
                WAREHOUSE_NAME,
                {', '.join(credit_columns)}
            FROM SNOWFLAKE.ORGANIZATION_USAGE.WAREHOUSE_METERING_HISTORY
            WHERE ACCOUNT_NAME = '{account_name}'
                AND DATE_TRUNC('day', START_TIME) >= '{first_day_str}'
                AND DATE_TRUNC('day', START_TIME) <= '{last_day_str}'
            GROUP BY WAREHOUSE_NAME
            ORDER BY TOTAL_CREDITS DESC
            """
            
            compute_df = session.sql(compute_query).to_pandas()
            
            # Ensure numeric columns
            numeric_cols = ['TOTAL_CREDITS', 'COMPUTE_CREDITS', 'CLOUD_SERVICES_CREDITS']
            for col in numeric_cols:
                if col in compute_df.columns:
                    compute_df[col] = pd.to_numeric(compute_df[col], errors='coerce').fillna(0)
                    
            # Process numeric columns
                
        except Exception as e:
            st.error(f"❌ Error getting compute details: {str(e)}")
            # Create empty dataframe with basic columns (only add credit columns if needed)
            compute_df = pd.DataFrame(columns=['WAREHOUSE_NAME', 'TOTAL_CREDITS'])
        
        # Return results (no data warnings hidden for cleaner interface)
            
        return usage_df, compute_df, storage_df
        
    except Exception as e:
        st.error(f"❌ Error generating monthly bill: {str(e)}")
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

# Sidebar filters
st.sidebar.header("🔍 Configuration")

# Load accounts
accounts_df = get_organization_accounts()

if len(accounts_df) > 0:
    # Account selection
    account_options = ['All Accounts'] + sorted(accounts_df['ACCOUNT_NAME'].unique().tolist())
    selected_account_filter = st.sidebar.selectbox("Account Scope", account_options)
    
    if selected_account_filter == 'All Accounts':
        selected_accounts = None
        analysis_accounts = accounts_df['ACCOUNT_NAME'].unique().tolist()
    else:
        selected_accounts = [selected_account_filter]
        analysis_accounts = [selected_account_filter]
    
    # Date range selection
    st.sidebar.markdown("**Time Period**")
    today = datetime.now()
    
    date_option = st.sidebar.radio(
        "Select Period",
        ["Last 30 Days", "Current Month", "Previous Month", "Year to Date", "Custom Range"]
    )
    
    if date_option == "Last 30 Days":
        start_date = (today - timedelta(days=30)).date()
        end_date = today.date()
    elif date_option == "Current Month":
        start_date = date(today.year, today.month, 1)
        end_date = today.date()
    elif date_option == "Previous Month":
        if today.month == 1:
            start_date = date(today.year - 1, 12, 1)
            end_date = date(today.year - 1, 12, 31)
        else:
            start_date = date(today.year, today.month - 1, 1)
            end_date = date(today.year, today.month, 1) - timedelta(days=1)
    elif date_option == "Year to Date":
        start_date = date(today.year, 1, 1)  # January 1st of current year
        end_date = today.date()
    else:
        col1, col2 = st.sidebar.columns(2)
        with col1:
            start_date = st.sidebar.date_input("Start", value=(today - timedelta(days=30)).date())
        with col2:
            end_date = st.sidebar.date_input("End", value=today.date())
    
    # Show selected date range
    st.sidebar.info(f"📅 Selected: {start_date} to {end_date}")
    
    # Cache management hidden for cleaner interface
    
    # Load data
    with st.spinner("Loading organization data..."):
        usage_df = get_usage_data(start_date, end_date, selected_accounts)
        compute_df = get_compute_data(start_date, end_date, selected_accounts)
        storage_df = get_storage_data(start_date, end_date, selected_accounts)
    
    if len(usage_df) > 0:
        # Summary metrics
        st.markdown("## 📊 Organization Overview")
        
        total_cost = usage_df['USAGE_IN_CURRENCY'].sum()
        unique_accounts = usage_df['ACCOUNT_NAME'].nunique()
        unique_services = usage_df['SERVICE_TYPE'].nunique()
        date_range_days = (end_date - start_date).days + 1
        avg_daily_cost = total_cost / date_range_days if date_range_days > 0 else 0
        
        # Calculate storage metrics
        total_storage_tb = 0
        storage_accounts = 0
        if len(storage_df) > 0:
            if 'AVERAGE_STORAGE_TB' in storage_df.columns:
                # Get latest storage usage per account
                latest_storage = storage_df.groupby('ACCOUNT_NAME')['AVERAGE_STORAGE_TB'].last()
                total_storage_tb = latest_storage.sum()
                storage_accounts = storage_df['ACCOUNT_NAME'].nunique()
            elif 'STORAGE_TB_ESTIMATE' in storage_df.columns:
                total_storage_tb = storage_df['STORAGE_TB_ESTIMATE'].mean()
                storage_accounts = storage_df['ACCOUNT_NAME'].nunique()
        
        col1, col2, col3, col4, col5 = st.columns(5)
        
        with col1:
            st.metric("Total Cost", f"${total_cost:,.2f}")
        with col2:
            st.metric("Active Accounts", unique_accounts)
        with col3:
            st.metric("Daily Average", f"${avg_daily_cost:,.2f}")
        with col4:
            st.metric("Services Used", unique_services)
        with col5:
            st.metric("Storage (TB)", f"{total_storage_tb:,.2f}")
            if storage_accounts > 0:
                st.caption(f"Across {storage_accounts} accounts")
        
        # Main tabs
        tab1, tab2, tab3, tab4, tab5 = st.tabs(["📈 Overview", "🏢 Accounts", "💾 Storage", "🧾 Monthly Bills", "📊 Analysis"])
        
        with tab1:
            st.markdown("### Usage Trends")
            
            # Daily cost trend
            daily_costs = usage_df.groupby('USAGE_DATE')['USAGE_IN_CURRENCY'].sum().reset_index()
            fig_daily = px.line(daily_costs, x='USAGE_DATE', y='USAGE_IN_CURRENCY', 
                              title='Daily Cost Trend')
            st.plotly_chart(fig_daily, use_container_width=True)
            
            # Cost breakdown
            col1, col2 = st.columns(2)
            
            with col1:
                # By account
                account_costs = usage_df.groupby('ACCOUNT_NAME')['USAGE_IN_CURRENCY'].sum().sort_values(ascending=False).head(10)
                fig_accounts = px.bar(x=account_costs.index, y=account_costs.values, 
                                    title='Top 10 Accounts by Cost')
                fig_accounts.update_xaxes(tickangle=45)
                st.plotly_chart(fig_accounts, use_container_width=True)
            
            with col2:
                # By service
                service_costs = usage_df.groupby('SERVICE_TYPE')['USAGE_IN_CURRENCY'].sum()
                fig_services = px.pie(values=service_costs.values, names=service_costs.index, 
                                    title='Cost by Service Type')
                st.plotly_chart(fig_services, use_container_width=True)
            
            # Storage trends if available
            if len(storage_df) > 0:
                st.markdown("### Storage Trends")
                
                col1, col2 = st.columns(2)
                
                with col1:
                    # Storage trend over time
                    if 'AVERAGE_STORAGE_TB' in storage_df.columns:
                        daily_storage = storage_df.groupby('USAGE_DATE')['AVERAGE_STORAGE_TB'].sum().reset_index()
                        fig_storage_trend = px.line(daily_storage, x='USAGE_DATE', y='AVERAGE_STORAGE_TB',
                                                  title='Daily Storage Usage (TB)')
                        st.plotly_chart(fig_storage_trend, use_container_width=True)
                    elif 'STORAGE_TB_ESTIMATE' in storage_df.columns:
                        daily_storage = storage_df.groupby('USAGE_DATE')['STORAGE_TB_ESTIMATE'].sum().reset_index()
                        fig_storage_trend = px.line(daily_storage, x='USAGE_DATE', y='STORAGE_TB_ESTIMATE',
                                                  title='Daily Storage Usage Estimate (TB)')
                        st.plotly_chart(fig_storage_trend, use_container_width=True)
                
                with col2:
                    # Storage by account
                    if 'AVERAGE_STORAGE_TB' in storage_df.columns:
                        account_storage = storage_df.groupby('ACCOUNT_NAME')['AVERAGE_STORAGE_TB'].sum().sort_values(ascending=False).head(10)
                        fig_account_storage = px.bar(x=account_storage.index, y=account_storage.values,
                                                   title='Top 10 Accounts by Storage (TB)')
                        fig_account_storage.update_xaxes(tickangle=45)
                        st.plotly_chart(fig_account_storage, use_container_width=True)
                    elif 'STORAGE_TB_ESTIMATE' in storage_df.columns:
                        account_storage = storage_df.groupby('ACCOUNT_NAME')['STORAGE_TB_ESTIMATE'].sum().sort_values(ascending=False).head(10)
                        fig_account_storage = px.bar(x=account_storage.index, y=account_storage.values,
                                                   title='Top 10 Accounts by Storage Estimate (TB)')
                        fig_account_storage.update_xaxes(tickangle=45)
                        st.plotly_chart(fig_account_storage, use_container_width=True)
        
        with tab2:
            st.markdown("### Account Analysis")
            
            # Account selector
            selected_account = st.selectbox("Select Account for Analysis", analysis_accounts)
            
            if selected_account:
                account_usage = usage_df[usage_df['ACCOUNT_NAME'] == selected_account]
                account_compute = compute_df[compute_df['ACCOUNT_NAME'] == selected_account] if len(compute_df) > 0 else pd.DataFrame()
                account_storage = storage_df[storage_df['ACCOUNT_NAME'] == selected_account] if len(storage_df) > 0 else pd.DataFrame()
                
                if len(account_usage) > 0:
                    # Account metrics
                    account_total = account_usage['USAGE_IN_CURRENCY'].sum()
                    account_services = account_usage['SERVICE_TYPE'].nunique()
                    account_days = account_usage['USAGE_DATE'].nunique()
                    
                    # Calculate account storage
                    account_storage_tb = 0
                    if len(account_storage) > 0:
                        if 'AVERAGE_STORAGE_TB' in account_storage.columns:
                            account_storage_tb = account_storage['AVERAGE_STORAGE_TB'].sum()
                        elif 'STORAGE_TB_ESTIMATE' in account_storage.columns:
                            account_storage_tb = account_storage['STORAGE_TB_ESTIMATE'].mean()
                    
                    col1, col2, col3, col4 = st.columns(4)
                    with col1:
                        st.metric("Total Cost", f"${account_total:,.2f}")
                    with col2:
                        st.metric("Services Used", account_services)
                    with col3:
                        st.metric("Active Days", account_days)
                    with col4:
                        st.metric("Storage (TB)", f"{account_storage_tb:,.2f}")
                    
                    # Account trends
                    account_daily = account_usage.groupby('USAGE_DATE')['USAGE_IN_CURRENCY'].sum().reset_index()
                    fig_account = px.line(account_daily, x='USAGE_DATE', y='USAGE_IN_CURRENCY',
                                        title=f'Daily Cost Trend for {selected_account}')
                    st.plotly_chart(fig_account, use_container_width=True)
                    
                    # Service breakdown
                    service_breakdown = account_usage.groupby('SERVICE_TYPE')['USAGE_IN_CURRENCY'].sum().reset_index()
                    fig_services = px.bar(service_breakdown, x='SERVICE_TYPE', y='USAGE_IN_CURRENCY',
                                        title=f'Service Costs for {selected_account}')
                    fig_services.update_xaxes(tickangle=45)
                    st.plotly_chart(fig_services, use_container_width=True)
                    
                    # Compute details if available
                    if len(account_compute) > 0:
                        st.markdown("#### Warehouse Usage")
                        
                        # Build aggregation dictionary based on available columns
                        agg_dict = {}
                        if 'CREDITS_USED' in account_compute.columns:
                            agg_dict['CREDITS_USED'] = 'sum'
                        if 'COMPUTE_CREDITS' in account_compute.columns:
                            agg_dict['COMPUTE_CREDITS'] = 'sum'
                        if 'CLOUD_SERVICES_CREDITS' in account_compute.columns:
                            agg_dict['CLOUD_SERVICES_CREDITS'] = 'sum'
                        
                        if agg_dict:  # Only aggregate if we have columns to aggregate
                            warehouse_summary = account_compute.groupby('WAREHOUSE_NAME').agg(agg_dict).round(4)
                            st.dataframe(warehouse_summary, use_container_width=True)
                        else:
                            st.info("📊 Warehouse data available but no credit columns found")
                            st.dataframe(account_compute, use_container_width=True)
                    
                    # Storage details if available
                    if len(account_storage) > 0:
                        st.markdown("#### Storage Usage")
                        
                        if 'AVERAGE_STORAGE_TB' in account_storage.columns:
                            # Show storage by service type if available
                            if 'SERVICE_TYPE' in account_storage.columns:
                                storage_summary = account_storage.groupby('SERVICE_TYPE').agg({
                                    'AVERAGE_STORAGE_TB': 'sum',
                                    'CREDITS': 'sum'
                                }).round(3)
                                storage_summary.columns = ['Storage (TB)', 'Storage Credits']
                                st.dataframe(storage_summary, use_container_width=True)
                            
                            # Storage trend for this account
                            storage_trend = account_storage.groupby('USAGE_DATE')['AVERAGE_STORAGE_TB'].sum().reset_index()
                            if len(storage_trend) > 1:
                                fig_storage = px.line(storage_trend, x='USAGE_DATE', y='AVERAGE_STORAGE_TB',
                                                    title=f'Storage Trend for {selected_account} (TB)')
                                st.plotly_chart(fig_storage, use_container_width=True)
                        elif 'STORAGE_TB_ESTIMATE' in account_storage.columns:
                            st.info("📊 Using storage estimates from usage data")
                            storage_trend = account_storage.groupby('USAGE_DATE')['STORAGE_TB_ESTIMATE'].sum().reset_index()
                            if len(storage_trend) > 1:
                                fig_storage = px.line(storage_trend, x='USAGE_DATE', y='STORAGE_TB_ESTIMATE',
                                                    title=f'Storage Estimate Trend for {selected_account} (TB)')
                                st.plotly_chart(fig_storage, use_container_width=True)
                        
                        # Show raw data
                        st.dataframe(account_storage, use_container_width=True)
        
        with tab3:
            st.markdown("### Storage Analysis")
            
            if len(storage_df) > 0:
                # Storage overview metrics
                if 'AVERAGE_STORAGE_TB' in storage_df.columns:
                    total_storage = storage_df.groupby('ACCOUNT_NAME')['AVERAGE_STORAGE_TB'].last().sum()
                    total_credits = storage_df['CREDITS'].sum()
                    unique_accounts_storage = storage_df['ACCOUNT_NAME'].nunique()
                    
                    # Service type breakdown if available
                    service_types = storage_df['SERVICE_TYPE'].nunique() if 'SERVICE_TYPE' in storage_df.columns else 1
                    
                    col1, col2, col3, col4 = st.columns(4)
                    with col1:
                        st.metric("Total Storage (TB)", f"{total_storage:,.2f}")
                    with col2:
                        st.metric("Storage Credits", f"{total_credits:,.2f}")
                    with col3:
                        st.metric("Accounts with Storage", unique_accounts_storage)
                    with col4:
                        st.metric("Service Types", service_types)
                elif 'STORAGE_TB_ESTIMATE' in storage_df.columns:
                    avg_storage = storage_df['STORAGE_TB_ESTIMATE'].mean()
                    unique_accounts_storage = storage_df['ACCOUNT_NAME'].nunique()
                    
                    col1, col2 = st.columns(2)
                    with col1:
                        st.metric("Avg Storage Estimate (TB)", f"{avg_storage:,.2f}")
                    with col2:
                        st.metric("Accounts with Storage", unique_accounts_storage)
                
                # Storage breakdown charts
                col1, col2 = st.columns(2)
                
                with col1:
                    # Storage by account
                    if 'AVERAGE_STORAGE_TB' in storage_df.columns:
                        account_storage = storage_df.groupby('ACCOUNT_NAME')['AVERAGE_STORAGE_TB'].sum().sort_values(ascending=False)
                        fig_account_storage = px.bar(x=account_storage.index, y=account_storage.values,
                                                   title='Storage by Account (TB)')
                        fig_account_storage.update_xaxes(tickangle=45)
                        st.plotly_chart(fig_account_storage, use_container_width=True)
                    elif 'STORAGE_TB_ESTIMATE' in storage_df.columns:
                        account_storage = storage_df.groupby('ACCOUNT_NAME')['STORAGE_TB_ESTIMATE'].sum().sort_values(ascending=False)
                        fig_account_storage = px.bar(x=account_storage.index, y=account_storage.values,
                                                   title='Storage Estimate by Account (TB)')
                        fig_account_storage.update_xaxes(tickangle=45)
                        st.plotly_chart(fig_account_storage, use_container_width=True)
                
                with col2:
                    # Storage credits by account
                    if 'CREDITS' in storage_df.columns:
                        credit_storage = storage_df.groupby('ACCOUNT_NAME')['CREDITS'].sum().sort_values(ascending=False).head(10)
                        fig_credit_storage = px.bar(x=credit_storage.index, y=credit_storage.values,
                                                  title='Top 10 Accounts by Storage Credits')
                        fig_credit_storage.update_xaxes(tickangle=45)
                        st.plotly_chart(fig_credit_storage, use_container_width=True)
                    elif 'SERVICE_TYPE' in storage_df.columns and 'AVERAGE_STORAGE_TB' in storage_df.columns:
                        # Storage by service type
                        service_storage = storage_df.groupby('SERVICE_TYPE')['AVERAGE_STORAGE_TB'].sum()
                        fig_service_storage = px.pie(values=service_storage.values, names=service_storage.index,
                                                    title='Storage by Service Type (TB)')
                        st.plotly_chart(fig_service_storage, use_container_width=True)
                
                # Storage trends over time
                if 'AVERAGE_STORAGE_TB' in storage_df.columns:
                    st.markdown("### Storage Trends Over Time")
                    
                    # Check if we have service types to separate
                    if 'SERVICE_TYPE' in storage_df.columns and storage_df['SERVICE_TYPE'].nunique() > 1:
                        # Storage trend by service type
                        daily_storage = storage_df.groupby(['USAGE_DATE', 'SERVICE_TYPE']).agg({
                            'AVERAGE_STORAGE_TB': 'sum',
                            'CREDITS': 'sum'
                        }).reset_index()
                        
                        fig_storage_trends = px.line(daily_storage, x='USAGE_DATE', y='AVERAGE_STORAGE_TB', 
                                                   color='SERVICE_TYPE', title='Storage Trends by Service Type (TB)')
                        st.plotly_chart(fig_storage_trends, use_container_width=True)
                        
                        # Credits trend
                        fig_credits_trends = px.line(daily_storage, x='USAGE_DATE', y='CREDITS', 
                                                   color='SERVICE_TYPE', title='Storage Credits Trends by Service Type')
                        st.plotly_chart(fig_credits_trends, use_container_width=True)
                    else:
                        # Simple storage trend
                        daily_storage = storage_df.groupby('USAGE_DATE')['AVERAGE_STORAGE_TB'].sum().reset_index()
                        fig_storage_trend = px.line(daily_storage, x='USAGE_DATE', y='AVERAGE_STORAGE_TB',
                                                  title='Total Storage Trend (TB)')
                        st.plotly_chart(fig_storage_trend, use_container_width=True)
                
                # Detailed storage breakdown
                st.markdown("### Detailed Storage Breakdown")
                
                # Account selector for detailed view
                storage_accounts = sorted(storage_df['ACCOUNT_NAME'].unique())
                selected_storage_account = st.selectbox("Select Account for Detailed Storage Analysis", 
                                                       ['All Accounts'] + storage_accounts)
                
                if selected_storage_account == 'All Accounts':
                    display_storage_df = storage_df
                else:
                    display_storage_df = storage_df[storage_df['ACCOUNT_NAME'] == selected_storage_account]
                
                if 'AVERAGE_STORAGE_TB' in display_storage_df.columns:
                    # Account and service level summary
                    if 'SERVICE_TYPE' in display_storage_df.columns:
                        storage_summary = display_storage_df.groupby(['ACCOUNT_NAME', 'SERVICE_TYPE']).agg({
                            'AVERAGE_STORAGE_TB': 'sum',
                            'CREDITS': 'sum',
                            'REGION': 'first'
                        }).round(3).reset_index()
                        
                        storage_summary.columns = ['Account', 'Service Type', 'Storage (TB)', 'Credits', 'Region']
                        storage_summary = storage_summary.sort_values('Storage (TB)', ascending=False)
                        st.dataframe(storage_summary, use_container_width=True)
                    else:
                        storage_summary = display_storage_df.groupby('ACCOUNT_NAME').agg({
                            'AVERAGE_STORAGE_TB': 'sum',
                            'CREDITS': 'sum'
                        }).round(3).reset_index()
                        
                        storage_summary.columns = ['Account', 'Storage (TB)', 'Credits']
                        storage_summary = storage_summary.sort_values('Storage (TB)', ascending=False)
                        st.dataframe(storage_summary, use_container_width=True)
                    
                    # Export storage data
                    if st.button("Export Storage Data"):
                        csv_data = storage_summary.to_csv(index=False)
                        st.download_button(
                            label="Download Storage Data CSV",
                            data=csv_data,
                            file_name=f"storage_analysis_{start_date}_{end_date}.csv",
                            mime="text/csv"
                        )
                else:
                    st.dataframe(display_storage_df, use_container_width=True)
            else:
                st.info("📊 No storage data available for the selected period and accounts.")
        
        with tab4:
            st.markdown("### Monthly Bill Generation")
            
            # Bill parameters
            col1, col2, col3 = st.columns(3)
            
            with col1:
                bill_account = st.selectbox("Account", analysis_accounts, key="bill_account")
            with col2:
                bill_year = st.selectbox("Year", range(2020, datetime.now().year + 1), 
                                       index=len(range(2020, datetime.now().year + 1)) - 1)
            with col3:
                bill_month = st.selectbox("Month", range(1, 13), index=datetime.now().month - 1,
                                        format_func=lambda x: datetime(2000, x, 1).strftime('%B'))
            
            if st.button("Generate Monthly Bill", type="primary"):
                with st.spinner("Generating bill..."):
                    usage_bill, compute_bill, storage_bill = generate_monthly_bill_simple(bill_account, bill_year, bill_month)
                
                if len(usage_bill) > 0:
                    month_name = datetime(bill_year, bill_month, 1).strftime('%B %Y')
                    
                    st.markdown(f"""
                    ### Monthly Bill: {bill_account}
                    **Period:** {month_name}  
                    **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
                    """)
                    
                    # Bill summary
                    total_bill = usage_bill['TOTAL_COST'].sum()
                    currency = usage_bill['CURRENCY'].iloc[0] if len(usage_bill) > 0 else 'USD'
                    
                    col1, col2 = st.columns(2)
                    with col1:
                        st.metric("Total Bill", f"${total_bill:,.2f} {currency}")
                    with col2:
                        st.metric("Services Billed", len(usage_bill))
                    
                    # Service breakdown
                    st.markdown("#### Service Breakdown")
                    usage_display = usage_bill[['SERVICE_TYPE', 'TOTAL_COST', 'USAGE_DAYS']].copy()
                    usage_display['TOTAL_COST'] = usage_display['TOTAL_COST'].apply(lambda x: f"${x:,.2f}")
                    st.dataframe(usage_display, use_container_width=True)
                    
                    # Compute details
                    if len(compute_bill) > 0:
                        st.markdown("#### Warehouse/Compute Details")
                        compute_display = compute_bill.copy()
                        # Only format columns that actually exist
                        credit_columns = ['TOTAL_CREDITS', 'COMPUTE_CREDITS', 'CLOUD_SERVICES_CREDITS']
                        for col in credit_columns:
                            if col in compute_display.columns:
                                compute_display[col] = compute_display[col].apply(lambda x: f"{x:,.4f}")
                        st.dataframe(compute_display, use_container_width=True)
                    else:
                        st.info("📊 No warehouse/compute data available for this billing period")
                    
                    # Storage details
                    if len(storage_bill) > 0:
                        st.markdown("#### Storage Details")
                        if 'SERVICE_TYPE' in storage_bill.columns:
                            storage_display = storage_bill.copy()
                            # Format storage columns
                            storage_columns = ['AVG_STORAGE_TB', 'TOTAL_STORAGE_CREDITS']
                            for col in storage_columns:
                                if col in storage_display.columns:
                                    storage_display[col] = storage_display[col].apply(lambda x: f"{x:,.3f}")
                            st.dataframe(storage_display, use_container_width=True)
                        elif 'STORAGE_TB_ESTIMATE' in storage_bill.columns:
                            st.info("📊 Storage estimate for billing period")
                            storage_display = storage_bill.copy()
                            storage_display['STORAGE_TB_ESTIMATE'] = storage_display['STORAGE_TB_ESTIMATE'].apply(lambda x: f"{x:,.3f}")
                            st.dataframe(storage_display, use_container_width=True)
                    else:
                        st.info("📊 No storage data available for this billing period")
                    
                    # Export option
                    if st.button("Export Bill to CSV"):
                        bill_export = usage_bill.copy()
                        bill_export['ACCOUNT'] = bill_account
                        bill_export['MONTH'] = month_name
                        csv_data = bill_export.to_csv(index=False)
                        st.download_button(
                            label="Download Bill CSV",
                            data=csv_data,
                            file_name=f"{bill_account}_bill_{bill_year}_{bill_month:02d}.csv",
                            mime="text/csv"
                        )
                else:
                    st.warning("No billing data found for the selected account and period.")
        
        with tab4:
            st.markdown("### Detailed Analysis")
            
            # Storage analysis section
            if len(storage_df) > 0:
                st.markdown("#### Storage Analysis")
                
                if 'AVERAGE_STORAGE_TB' in storage_df.columns:
                    storage_summary = storage_df.groupby('ACCOUNT_NAME').agg({
                        'AVERAGE_STORAGE_TB': ['sum', 'mean'],
                        'CREDITS': ['sum', 'mean'],
                        'SERVICE_TYPE': 'nunique'
                    }).round(3)
                    storage_summary.columns = ['Total Storage (TB)', 'Avg Storage (TB)', 'Total Credits', 'Avg Credits', 'Service Types']
                    storage_summary = storage_summary.sort_values('Total Storage (TB)', ascending=False)
                    st.dataframe(storage_summary, use_container_width=True)
                elif 'STORAGE_TB_ESTIMATE' in storage_df.columns:
                    storage_summary = storage_df.groupby('ACCOUNT_NAME').agg({
                        'STORAGE_TB_ESTIMATE': ['sum', 'mean', 'count']
                    }).round(3)
                    storage_summary.columns = ['Total Storage Est. (TB)', 'Avg Storage Est. (TB)', 'Records']
                    storage_summary = storage_summary.sort_values('Total Storage Est. (TB)', ascending=False)
                    st.dataframe(storage_summary, use_container_width=True)
            
            # Account comparison
            if len(analysis_accounts) > 1:
                st.markdown("#### Account Comparison")
                account_summary = usage_df.groupby('ACCOUNT_NAME').agg({
                    'USAGE_IN_CURRENCY': ['sum', 'mean'],
                    'SERVICE_TYPE': 'nunique',
                    'USAGE_DATE': 'nunique'
                }).round(2)
                account_summary.columns = ['Total Cost ($)', 'Avg Daily Cost ($)', 'Services', 'Active Days']
                account_summary = account_summary.sort_values('Total Cost ($)', ascending=False)
                st.dataframe(account_summary, use_container_width=True)
            
            # Service analysis
            st.markdown("#### Service Analysis")
            service_summary = usage_df.groupby('SERVICE_TYPE').agg({
                'USAGE_IN_CURRENCY': ['sum', 'mean', 'count'],
                'ACCOUNT_NAME': 'nunique'
            }).round(4)
            service_summary.columns = ['Total Cost ($)', 'Avg Cost ($)', 'Usage Records', 'Accounts Using']
            service_summary = service_summary.sort_values('Total Cost ($)', ascending=False)
            st.dataframe(service_summary, use_container_width=True)
            
            # Raw data export
            st.markdown("#### Data Export")
            if st.button("Export All Usage Data"):
                csv_data = usage_df.to_csv(index=False)
                st.download_button(
                    label="Download Usage Data CSV",
                    data=csv_data,
                    file_name=f"org_usage_{start_date}_{end_date}.csv",
                    mime="text/csv"
                )
    
    else:
        st.warning("No usage data found for the selected period and accounts.")

else:
    st.error("Unable to load organization accounts. Please check your permissions.")

# Footer
st.markdown("---")
st.markdown("""
### About This Dashboard
- **Data Source**: `SNOWFLAKE.ORGANIZATION_USAGE` schema
- **Features**: Organization analysis, account breakdowns, monthly billing
- **Requirements**: GLOBALORGADMIN role or organization usage permissions
- **Last Updated**: """ + datetime.now().strftime('%Y-%m-%d %H:%M:%S'))