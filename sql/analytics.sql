-- Run against the seeded database. Money is whole INR.

-- Q1: collected orders and revenue per parlour with at least one collected order
SELECT p.id, p.name, COUNT(o.id) AS collected_orders, SUM(o.total_inr) AS revenue_inr
FROM parlours AS p
INNER JOIN orders AS o ON o.parlour_id = p.id
WHERE o.status = 'collected'
GROUP BY p.id, p.name
ORDER BY revenue_inr DESC;

-- Q2: as Q1, only parlours with revenue above INR 20000
SELECT p.id, p.name, SUM(o.total_inr) AS revenue_inr
FROM parlours AS p
INNER JOIN orders AS o ON o.parlour_id = p.id
WHERE o.status = 'collected'
GROUP BY p.id, p.name
HAVING SUM(o.total_inr) > 20000
ORDER BY revenue_inr DESC;

-- Q3a: parlours with no order at all.
-- The LEFT JOIN keeps one row with NULL order columns: COUNT(*) counts that row,
-- COUNT(o.id) skips NULLs.
SELECT p.id, p.name, COUNT(o.id) AS count_order_id, COUNT(*) AS count_star
FROM parlours AS p
LEFT JOIN orders AS o ON o.parlour_id = p.id
WHERE o.id IS NULL
GROUP BY p.id, p.name
ORDER BY p.id;

-- Q3b: products that appear in no order line
SELECT pr.id, pr.parlour_id, pr.name
FROM products AS pr
LEFT JOIN order_items AS oi ON oi.product_id = pr.id
WHERE oi.product_id IS NULL
ORDER BY pr.id;

-- Q4: top five customers by collected spend
SELECT u.id, u.full_name, COUNT(o.id) AS orders, SUM(o.total_inr) AS total_spent_inr,
       ROUND(AVG(o.total_inr), 1) AS avg_order_inr
FROM users AS u
INNER JOIN orders AS o ON o.customer_id = u.id
WHERE o.status = 'collected'
GROUP BY u.id, u.full_name
ORDER BY total_spent_inr DESC, u.id
LIMIT 5;

-- Q5: top three products by units sold in collected orders
SELECT pr.id, pr.name, SUM(oi.quantity) AS units
FROM products AS pr
INNER JOIN order_items AS oi ON oi.product_id = pr.id
INNER JOIN orders AS o ON o.id = oi.order_id
WHERE o.status = 'collected'
GROUP BY pr.id, pr.name
ORDER BY units DESC, pr.id
LIMIT 3;
