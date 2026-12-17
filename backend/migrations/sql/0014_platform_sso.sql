-- Platform sign-in (SSO) on WorkflowHub: people are known by the platform's own user id ("sub"), because an
-- e-mail address can change or pass to someone else. The first sign-in links an existing account with the same
-- e-mail, or (when the deployment allows it) creates one in the platform workspace firm.
ALTER TABLE users ADD COLUMN platform_id text;
CREATE UNIQUE INDEX ux_users_platform_id ON users (platform_id) WHERE platform_id IS NOT NULL;

-- A sign-in has no firm context yet, so RLS hides every user. This SECURITY DEFINER function is the one place
-- that looks across firms (the pattern of platform_user_by_email); the request itself then runs in an ordinary
-- firm-scoped transaction as the user it returns.
--   p_new_role    role for a person seen for the first time; NULL = do not create accounts
--   p_fixed_role  role the deployment's settings give this person; NULL = leave the role as it is
-- outcome: ok | linked | created, or a refusal: inactive | ambiguous | email_taken | no_email | unknown
CREATE OR REPLACE FUNCTION platform_sign_in(
    p_sub text, p_email text, p_name text, p_firm uuid, p_firm_name text, p_new_role text, p_fixed_role text
) RETURNS TABLE (outcome text, user_id uuid, firm_id uuid, role text, email text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public AS $$
#variable_conflict use_column
DECLARE
    u       users%ROWTYPE;
    addr    text := lower(btrim(coalesce(p_email, '')));
    result  text := 'ok';
    free    integer;
BEGIN
    IF coalesce(btrim(p_sub), '') = '' THEN
        RAISE EXCEPTION 'platform_sign_in: empty platform id';
    END IF;

    SELECT * INTO u FROM users WHERE platform_id = p_sub;
    IF NOT FOUND THEN
        -- two first requests at once (the console sends several) must not create two accounts
        PERFORM pg_advisory_xact_lock(hashtext('platform_sign_in'));
        SELECT * INTO u FROM users WHERE platform_id = p_sub;
    END IF;

    IF u.id IS NULL THEN
        IF addr = '' THEN
            RETURN QUERY SELECT 'no_email', NULL::uuid, NULL::uuid, NULL::text, NULL::text;
            RETURN;
        END IF;
        SELECT count(*) INTO free FROM users x
         WHERE lower(x.email) = addr AND x.is_active AND x.platform_id IS NULL;
        IF free > 1 THEN
            RETURN QUERY SELECT 'ambiguous', NULL::uuid, NULL::uuid, NULL::text, NULL::text;
            RETURN;
        ELSIF free = 1 THEN
            UPDATE users x SET platform_id = p_sub
             WHERE lower(x.email) = addr AND x.is_active AND x.platform_id IS NULL
            RETURNING x.* INTO u;
            result := 'linked';
        ELSIF EXISTS (SELECT 1 FROM users x WHERE lower(x.email) = addr) THEN
            -- deactivated, or already another platform user's account: never hand it over
            RETURN QUERY SELECT 'email_taken', NULL::uuid, NULL::uuid, NULL::text, NULL::text;
            RETURN;
        ELSIF p_new_role IS NULL THEN
            RETURN QUERY SELECT 'unknown', NULL::uuid, NULL::uuid, NULL::text, NULL::text;
            RETURN;
        ELSE
            INSERT INTO firms (id, name) VALUES (p_firm, p_firm_name) ON CONFLICT (id) DO NOTHING;
            INSERT INTO users (firm_id, email, name, role, platform_id)
            VALUES (p_firm, addr, coalesce(nullif(btrim(p_name), ''), split_part(addr, '@', 1)),
                    coalesce(p_fixed_role, p_new_role), p_sub)
            RETURNING * INTO u;
            result := 'created';
        END IF;
    END IF;

    IF NOT u.is_active THEN
        RETURN QUERY SELECT 'inactive', NULL::uuid, NULL::uuid, NULL::text, NULL::text;
        RETURN;
    END IF;
    IF p_fixed_role IS NOT NULL AND u.role <> p_fixed_role THEN
        UPDATE users x SET role = p_fixed_role WHERE x.id = u.id RETURNING x.* INTO u;
    END IF;
    RETURN QUERY SELECT result, u.id, u.firm_id, u.role, u.email;
END
$$;

REVOKE ALL ON FUNCTION platform_sign_in(text, text, text, uuid, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform_sign_in(text, text, text, uuid, text, text, text) TO app_user;
